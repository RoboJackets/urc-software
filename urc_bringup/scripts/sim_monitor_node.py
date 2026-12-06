"""Read-only ROS subscriptions for simulation performance and arm response."""

import math
import time

from controller_manager_msgs.srv import ListControllers
from geometry_msgs.msg import PoseStamped
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import Image, JointState, LaserScan
from sim_monitor_metrics import (
    GoalResponse, SimulationClock, StreamRate, joint_errors, pose_error, pose_values,
)
from trajectory_msgs.msg import JointTrajectory


class SimulationMonitor(Node):
    def __init__(self, skip_images=False):
        super().__init__('sim_performance_monitor')
        self.stale_after = self._positive('stale_after_s', 3.0)
        self.dwell = self._positive('settle_dwell_s', 0.2)
        self.position_tolerance = self._positive('ik_position_tolerance_m', 0.005)
        self.orientation_tolerance = self._positive('ik_orientation_tolerance_rad', 0.035)
        self.linear_tolerance = self._positive('fk_linear_tolerance_m', 0.002)
        self.angular_tolerance = self._positive('fk_angular_tolerance_rad', 0.03)
        self.linear_joints = set(self.declare_parameter('linear_joints', ['joint1']).value)
        self.clock = SimulationClock()
        self.ik = GoalResponse(self.dwell, self.stale_after)
        self.fk = GoalResponse(self.dwell, self.stale_after)
        self.ik_frame = None
        self.mode, self.mode_received = 'unknown', None
        self.mode_request = None
        self.next_mode_check = 0.0
        self.rates = {name: StreamRate() for name in (
            'joints', 'camera', 'lidar', 'ik_command', 'ik_feedback', 'fk_command')}
        self.topics = {}
        self.subscriptions_owned = []
        self._subscribe('clock', '/clock', Clock, self._on_clock)
        self._subscribe('joints', '/joint_states', JointState, self._joints)
        self._subscribe('ik_command', '/cartesian_motion_controller/target_frame',
                        PoseStamped, self._ik_command)
        self._subscribe('ik_feedback', '/cartesian_motion_controller/current_pose',
                        PoseStamped, self._ik_feedback)
        self._subscribe('fk_command', '/joint_trajectory_controller/joint_trajectory',
                        JointTrajectory, self._fk_command)
        self._subscribe('lidar', '/scan', LaserScan, self._raw_callback('lidar'), raw=True)
        if not skip_images:
            self._subscribe('camera', '/arm_camera/image_raw', Image,
                            self._raw_callback('camera'), raw=True)
        manager = self.declare_parameter('controller_manager', '/controller_manager').value
        self.mode_client = self.create_client(
            ListControllers, manager.rstrip('/') + '/list_controllers')

    def _positive(self, name, default):
        value = self.declare_parameter(name, default).value
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f'{name} must be finite and positive')
        return value

    def _subscribe(self, name, default, message_type, callback, raw=False):
        topic = self.declare_parameter(name + '_topic', default).value
        self.topics[name] = topic
        self.subscriptions_owned.append(self.create_subscription(
            message_type, topic, callback,
            QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT), raw=raw))

    def _raw_callback(self, name):
        def callback(payload):
            self.rates[name].receive(time.monotonic(), len(payload))
        return callback

    def _on_clock(self, message):
        sim = message.clock.sec + message.clock.nanosec * 1e-9
        if self.clock.sim is not None and sim < self.clock.sim:
            self.ik = GoalResponse(self.dwell, self.stale_after)
            self.fk = GoalResponse(self.dwell, self.stale_after)
        self.clock.receive(sim, time.monotonic())

    def _ik_command(self, message):
        now = time.monotonic()
        self.rates['ik_command'].receive(now)
        values = pose_values(message.pose)
        if values is None or not message.header.frame_id:
            return
        # q and -q express the same rotation; retain a consistent representation.
        if self.ik.goal is not None:
            dot = sum(a * b for a, b in zip(values[3:], self.ik.goal[3:]))
            if dot < 0:
                values = values[:3] + tuple(-value for value in values[3:])
        if message.header.frame_id != self.ik_frame:
            self.ik = GoalResponse(self.dwell, self.stale_after)
        self.ik_frame = message.header.frame_id
        self.ik.command(values, now)

    def _ik_feedback(self, message):
        now = time.monotonic()
        self.rates['ik_feedback'].receive(now)
        values = pose_values(message.pose)
        if values is None or self.ik.goal is None or message.header.frame_id != self.ik_frame:
            return
        errors = pose_error(self.ik.goal, values)
        self.ik.feedback(errors, errors[0] <= self.position_tolerance
                         and errors[1] <= self.orientation_tolerance, now)

    def _fk_command(self, message):
        now = time.monotonic()
        self.rates['fk_command'].receive(now)
        if not message.points:
            self.fk = GoalResponse(self.dwell, self.stale_after)
            return
        names, values = message.joint_names, message.points[-1].positions
        if (not names or len(names) != len(values) or len(set(names)) != len(names)
                or not all(math.isfinite(value) for value in values)):
            return
        self.fk.command(tuple(sorted(zip(names, values))), now)

    def _joints(self, message):
        now = time.monotonic()
        self.rates['joints'].receive(now)
        if (len(message.name) != len(message.position)
                or len(set(message.name)) != len(message.name)
                or not all(math.isfinite(value) for value in message.position)):
            return
        if self.fk.goal is None:
            return
        errors = joint_errors(self.fk.goal, dict(zip(message.name, message.position)),
                              self.linear_joints)
        if errors is not None:
            self.fk.feedback(errors, errors[0] <= self.linear_tolerance
                             and errors[1] <= self.angular_tolerance, now)

    def poll_mode(self, now):
        if (self.mode_request is not None or now < self.next_mode_check
                or not self.mode_client.service_is_ready()):
            return
        self.next_mode_check = now + 2.0
        self.mode_request = self.mode_client.call_async(ListControllers.Request())
        self.mode_request.add_done_callback(self._mode_response)

    def _mode_response(self, future):
        self.mode_request = None
        if future.exception() is not None:
            return
        active = [controller.name for controller in future.result().controller
                  if controller.state == 'active' and controller.name in (
                      'cartesian_motion_controller', 'joint_trajectory_controller')]
        mode = 'unknown'
        if len(active) == 1:
            mode = 'IK' if active[0] == 'cartesian_motion_controller' else 'FK'
        self.mode = mode
        self.mode_received = time.monotonic()

    def _active_mode(self, now):
        if self.mode_received is None or now - self.mode_received > 5.0:
            return 'unknown'
        return self.mode

    def sample(self, now, wall_delta):
        result, sim_delta = self.clock.sample(now, wall_delta, self.stale_after)
        result['active_arm_mode'] = self._active_mode(now)
        for name, rate in self.rates.items():
            result.update(rate.sample(name, now, wall_delta, sim_delta))
        result.update(self.ik.sample('ik', now, ('position_error_m', 'orientation_error_rad')))
        result.update(self.fk.sample('fk', now, ('linear_error_m', 'angular_error_rad')))
        return result
