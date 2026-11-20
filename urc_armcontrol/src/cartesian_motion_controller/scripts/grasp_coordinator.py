#!/usr/bin/env python3
"""Coordinate grasp targets, ROS feedback, and closure in one node module."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
import threading
import time
from xml.etree.ElementTree import ParseError

from controller_manager_msgs.srv import ListControllers
from geometry_msgs.msg import PointStamped, PoseStamped
import numpy as np
import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from rclpy.time import Time
from scipy.spatial.transform import Rotation
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import SetBool, Trigger
from tf2_ros import Buffer, TransformException, TransformListener
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
from urc_msgs.msg import GripperTelemetry

from arm_reachability import (
    ArmKinematics, joint_feedback_within_limits, plan_grasp, pose_error, transform,
)


@dataclass(frozen=True)
class GraspGoal:
    anchor: np.ndarray
    hold: np.ndarray
    targets: list
    seed: np.ndarray
    rover: np.ndarray


def point_pose(io, message):
    if not message.header.frame_id:
        raise ValueError('Target must name its reference frame')
    matrix = io.lookup(io.fixed, io.tool)
    source = io.lookup(io.fixed, message.header.frame_id, Time.from_msg(message.header.stamp))
    pose = PoseStamped(header=message.header)
    pose.pose.position.x, pose.pose.position.y, pose.pose.position.z = (
        message.point.x, message.point.y, message.point.z)
    quaternion = Rotation.from_matrix(source[:3, :3].T @ matrix[:3, :3]).as_quat()
    orientation = pose.pose.orientation
    orientation.x, orientation.y, orientation.z, orientation.w = map(float, quaternion)
    return pose


def prepare_goal(io, message):
    if not message.header.frame_id:
        raise ValueError('Target must name its reference frame')
    position, orientation = message.pose.position, message.pose.orientation
    values = [position.x, position.y, position.z, orientation.x,
              orientation.y, orientation.z, orientation.w]
    if not np.isfinite(values).all() or abs(np.linalg.norm(values[3:]) - 1) > 0.001:
        raise ValueError('Target requires finite coordinates and a unit quaternion')
    stamped = message.header.stamp.sec or message.header.stamp.nanosec
    if stamped and not io.fresh_stamp(message.header.stamp):
        raise ValueError('Target timestamp is stale or in the future')
    source = io.lookup(io.fixed, message.header.frame_id, Time.from_msg(message.header.stamp))
    target = source @ transform(values[:3], values[3:])
    anchor = io.lookup(io.fixed, io.base)
    hold = io.lookup(io.base, io.tool)
    local = np.linalg.inv(anchor) @ target
    distance = io.settings['approach_distance_m']
    count = io.settings['approach_segments']
    targets = [local.copy() for _ in range(count + 1)]
    for index, waypoint in enumerate(targets):
        waypoint[:3, 3] -= local[:3, 2] * distance * (1 - index / count)
    seed = np.array([io.joints[name] for name in io.model.names])
    return GraspGoal(anchor, hold, targets, seed, io.lookup(io.base, io.rover))


class GraspInterfaces:
    def __init__(self, node):
        self.node = node
        self.model = None
        self.joints = {}
        self.joint_times = {}
        self.joint_stamp = None
        self.telemetry = None
        self.telemetry_time = None
        self.telemetry_problem = 'no gripper telemetry received'
        self.description = None
        self.buffer = Buffer()
        self.listener = TransformListener(self.buffer, node)
        self.base = self.parameter('base_frame', 'arm_base_link')
        self.tool = self.parameter('tool_frame', 'tool0')
        self.fixed = self.parameter('fixed_frame', 'world')
        self.rover = self.parameter('rover_frame', 'base_link')
        self.finger = self.parameter('gripper_joint', 'left_finger_joint')
        self.require_contact_feedback = self.parameter('require_contact_feedback', False)
        if not isinstance(self.require_contact_feedback, bool):
            raise ValueError('require_contact_feedback must be a boolean')
        self.settings = {}
        for name, default in {
            'feedback_timeout_s': 1.0, 'transform_timeout_s': 0.5,
            'approach_distance_m': 0.05, 'open_width_m': 0.07,
            'position_tolerance_m': 0.005, 'orientation_tolerance_rad': 0.05,
            'settle_time_s': 0.5, 'settle_speed_mps': 0.01,
            'settle_speed_radps': 0.05, 'stage_timeout_s': 20.0,
            'closing_speed_mps': 0.005, 'contact_force_n': 1.0,
            'contact_settle_s': 0.3, 'width_tolerance_m': 0.001,
            'gripper_command_duration_s': 0.1, 'planning_timeout_s': 15.0,
            'reposition_step_m': 0.1, 'reposition_max_m': 1.0,
            'ownership_timeout_s': 1.0, 'controller_timeout_s': 2.0,
        }.items():
            value = self.parameter(name, default)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be finite and positive')
            self.settings[name] = value
        for name, default in {'ik_max_evaluations': 80, 'reposition_directions': 8,
                              'approach_segments': 5}.items():
            value = self.parameter(name, default)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(f'{name} must be a positive integer')
            self.settings[name] = value
        if self.settings['reposition_step_m'] > self.settings['reposition_max_m']:
            raise ValueError('Reposition step exceeds search radius')
        self.arm = node.create_publisher(PoseStamped, self.parameter(
            'cartesian_command_topic', '/cartesian_motion_controller/target_frame'), 1)
        self.gripper = node.create_publisher(JointTrajectory, self.parameter(
            'gripper_command_topic', '/gripper_controller/joint_trajectory'), 1)
        self.status = node.create_publisher(String, self.parameter(
            'status_topic', '/grasp/status'),
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.subscriptions = [
            node.create_subscription(
                String, self.parameter('description_topic', '/robot_description'),
                self._description,
                QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)),
            node.create_subscription(
                JointState, self.parameter('joint_states_topic', '/joint_states'),
                self._joints, qos_profile_sensor_data),
            node.create_subscription(GripperTelemetry, self.parameter(
                'gripper_telemetry_topic', '/gripper/telemetry'), self._telemetry, 10),
        ]

    def parameter(self, name, default):
        value = self.node.declare_parameter(name, default).value
        if isinstance(default, str) and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f'{name} must be a nonempty string')
        return value

    def _description(self, message):
        if message.data == self.description:
            return
        self.model = None
        self.description = message.data
        try:
            model = ArmKinematics(message.data, self.base, self.tool, self.finger)
            width = self.settings['open_width_m']
            if not 2 * model.finger.lower <= width <= 2 * model.finger.upper:
                raise ValueError('open_width_m exceeds URDF gripper limits')
            if self.settings['closing_speed_mps'] > 2 * model.finger.velocity:
                raise ValueError('closing_speed_mps exceeds URDF finger velocity')
            self.model = model
        except (ParseError, TypeError, ValueError) as error:
            self.report(f'Invalid grasp model: {error}')

    def _joints(self, message):
        if (len(message.name) != len(message.position)
                or len(set(message.name)) != len(message.name)):
            return
        for name, value in zip(message.name, message.position):
            if math.isfinite(value):
                self.joints[name] = value
                self.joint_times[name] = time.monotonic()
        self.joint_stamp = message.header.stamp

    def _telemetry(self, message):
        values = [message.opening_width_m, message.opening_speed_mps,
                  message.left_force_n, message.right_force_n]
        invalid_motion = not all(math.isfinite(value) for value in values[:2])
        invalid_contact = not all(math.isfinite(value) and value >= 0 for value in values[2:])
        if invalid_motion or (self.require_contact_feedback and invalid_contact):
            self.telemetry = None
            self.telemetry_problem = (
                f'invalid gripper telemetry: width={values[0]}, speed={values[1]}, '
                f'left_force={values[2]}, right_force={values[3]}; '
                'NaN forces mean contact feedback is missing, stale, or invalid')
            return
        self.telemetry_problem = None
        self.telemetry, self.telemetry_time = message, time.monotonic()

    def fresh_stamp(self, stamp):
        age = (self.node.get_clock().now() - Time.from_msg(stamp)).nanoseconds / 1e9
        return 0 <= age <= self.settings['feedback_timeout_s']

    def ready(self):
        return self.readiness_problem() is None

    def readiness_problem(self):
        if self.model is None:
            return 'valid arm/gripper URDF model unavailable; check earlier model errors'
        if self.telemetry is None:
            return self.telemetry_problem
        if self.joint_stamp is None:
            return 'no joint feedback received'
        now, timeout = time.monotonic(), self.settings['feedback_timeout_s']
        if now - self.telemetry_time > timeout:
            return 'gripper telemetry reception is stale'
        if not self.fresh_stamp(self.telemetry.header.stamp):
            return 'gripper telemetry timestamp is stale or in the future; check use_sim_time'
        if not self.fresh_stamp(self.joint_stamp):
            return 'joint feedback timestamp is stale or in the future; check use_sim_time'
        for joint in self.model.joints:
            if joint.name not in self.joint_times:
                return f'no feedback received for {joint.name}'
            if now - self.joint_times[joint.name] > timeout:
                return f'feedback reception is stale for {joint.name}'
            if not joint_feedback_within_limits(
                    self.joints[joint.name], joint.lower, joint.upper):
                return f'{joint.name} feedback is outside URDF limits'
        width = self.telemetry.opening_width_m
        if not 2 * self.model.finger.lower <= width <= 2 * self.model.finger.upper:
            return f'gripper opening width {width:.6f} m is outside URDF limits'
        return None

    def lookup(self, target, source, stamp=None):
        message = self.buffer.lookup_transform(target, source, Time() if stamp is None else stamp)
        if message.header.stamp.sec or message.header.stamp.nanosec:
            elapsed = self.node.get_clock().now() - Time.from_msg(message.header.stamp)
            age = elapsed.nanoseconds / 1e9
            if not 0 <= age <= self.settings['transform_timeout_s']:
                raise ValueError(f'Stale transform: {source} to {target}')
        translation, rotation = message.transform.translation, message.transform.rotation
        return transform([translation.x, translation.y, translation.z],
                         [rotation.x, rotation.y, rotation.z, rotation.w])

    def command_arm(self, matrix):
        message = PoseStamped()
        message.header.frame_id = self.base
        message.header.stamp = self.node.get_clock().now().to_msg()
        position = message.pose.position
        position.x, position.y, position.z = map(float, matrix[:3, 3])
        quaternion = Rotation.from_matrix(matrix[:3, :3]).as_quat()
        orientation = message.pose.orientation
        orientation.x, orientation.y, orientation.z, orientation.w = map(float, quaternion)
        self.arm.publish(message)

    def command_width(self, width):
        finger = self.model.finger
        position = float(np.clip(width / 2, finger.lower, finger.upper))
        current = self.telemetry.opening_width_m / 2 if self.telemetry else position
        duration = max(self.settings['gripper_command_duration_s'],
                       1.5 * abs(position - current) / finger.velocity)
        point = JointTrajectoryPoint(positions=[position], velocities=[0.0])
        seconds, nanoseconds = divmod(int(duration * 1e9), 10**9)
        point.time_from_start.sec, point.time_from_start.nanosec = seconds, nanoseconds
        self.gripper.publish(JointTrajectory(joint_names=[finger.name], points=[point]))

    def report(self, message):
        self.status.publish(String(data=message))
        self.node.get_logger().info(message)


class GraspSequence:
    def __init__(self, targets, settings, now):
        self.targets, self.settings = targets, settings
        self.stage = 'opening'
        self.index = 0
        self.started = now
        self.settled_since = None
        self.previous_pose = None
        self.previous_time = now
        self.contact_since = None
        self.hold_width = None
        self.contact_pattern = None

    def _transition(self, stage, now):
        self.stage, self.started = stage, now
        self.settled_since = None

    def advance(self, now, actual, telemetry, minimum_width):
        """Return (arm target, width command, terminal result)."""
        settings = self.settings
        if now - self.started > settings['stage_timeout_s']:
            return None, telemetry.opening_width_m, f'failed: {self.stage} timed out'
        target = self.targets[self.index]
        error = pose_error(actual, target)
        speed = np.full(6, np.inf)
        if self.previous_pose is not None and now > self.previous_time:
            speed = pose_error(actual, self.previous_pose) / (now - self.previous_time)
        self.previous_pose, self.previous_time = actual.copy(), now
        width = telemetry.opening_width_m
        if self.stage == 'opening':
            if abs(width - settings['open_width_m']) <= settings['width_tolerance_m']:
                self._transition('approaching', now)
            return None, settings['open_width_m'], None
        if self.stage == 'approaching':
            settled = (np.linalg.norm(error[:3]) <= settings['position_tolerance_m']
                       and np.linalg.norm(error[3:]) <= settings['orientation_tolerance_rad']
                       and np.linalg.norm(speed[:3]) <= settings['settle_speed_mps']
                       and np.linalg.norm(speed[3:]) <= settings['settle_speed_radps'])
            if not settled:
                self.settled_since = None
            elif self.settled_since is None:
                self.settled_since = now
            if (self.settled_since is not None
                    and now - self.settled_since >= settings['settle_time_s']):
                if self.index + 1 < len(self.targets):
                    self.index += 1
                    self._transition('approaching', now)
                else:
                    self._transition('closing', now)
            return target, None, None
        if (np.linalg.norm(error[:3]) > settings['position_tolerance_m']
                or np.linalg.norm(error[3:]) > settings['orientation_tolerance_rad']):
            return target, width, 'failed: arm moved away from grasp pose during closure'
        forces = np.array([telemetry.left_force_n, telemetry.right_force_n])
        contacts = np.isfinite(forces) & (forces >= settings['contact_force_n'])
        if contacts.any():
            if self.contact_since is None:
                self.contact_since, self.hold_width = now, width
            pattern = tuple(contacts)
            if pattern != self.contact_pattern:
                self.contact_pattern, self.contact_since = pattern, now
            if now - self.contact_since >= settings['contact_settle_s']:
                result = ('succeeded: bilateral contact' if contacts.all()
                          else 'failed: one-sided contact')
                return target, self.hold_width, result
            return target, self.hold_width, None
        if self.contact_since is not None:
            return target, self.hold_width, 'failed: contact lost while settling'
        if width <= minimum_width + settings['width_tolerance_m']:
            if not np.isfinite(forces).all():
                return target, width, 'failed: gripper closed; contact feedback unavailable'
            return target, width, 'failed: gripper closed without an object'
        return target, max(minimum_width, width - settings['closing_speed_mps'] * 0.05), None


class GraspCoordinator(Node):
    def __init__(self):
        super().__init__('grasp_coordinator')
        # rclpy declares this before user parameters; redeclare to retain explicit overrides.
        self.undeclare_parameter('use_sim_time')
        self.declare_parameter('use_sim_time', True)
        self.io = GraspInterfaces(self)
        self.settings = self.io.settings
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.planning = None
        self.cancelled = threading.Event()
        self.sequence = None
        self.owned = False
        self.ownership_future = None
        self.ownership_sent = 0.0
        self.renew_at = 0.0
        self.releasing = False
        self.controllers_ok = False
        self.controller_problem = 'no controller-manager status received'
        self.controllers_at = 0.0
        self.controller_future = None
        self.model = None
        self.anchor = None
        self.targets = None
        self.hold = None
        self.last_stage = None
        self.ownership = self.create_client(SetBool, self.io.parameter(
            'grasp_ownership_service', '/arm/grasp_control'))
        manager = self.io.parameter('controller_manager', '/controller_manager')
        self.cartesian_controller = self.io.parameter(
            'cartesian_controller', 'cartesian_motion_controller')
        self.gripper_controller = self.io.parameter('gripper_controller', 'gripper_controller')
        self.controllers = self.create_client(
            ListControllers, manager.rstrip('/') + '/list_controllers')
        self.pose_subscription = self.create_subscription(PoseStamped, self.io.parameter(
            'pose_topic', '/grasp/target'), self._request, 1)
        self.point_subscription = self.create_subscription(PointStamped, self.io.parameter(
            'point_topic', '/grasp/point'), self._point, 1)
        self.cancel_service = self.create_service(Trigger, self.io.parameter(
            'cancel_service', '/grasp/cancel'), self._cancel)
        self.timer = self.create_timer(0.05, self._tick)
        self.discovery_timer = self.create_timer(0.5, self._discover)
        self.io.report('idle: select IK mode before sending a grasp target'
                       + ('; contact-feedback readiness check disabled'
                          if not self.io.require_contact_feedback else ''))

    def _point(self, message):
        try:
            self._request(point_pose(self.io, message))
        except (TransformException, ValueError) as error:
            self.io.report(f'rejected: {error}')

    def _request(self, message):
        if (self.planning is not None or self.sequence is not None
                or self.owned or self.ownership_future):
            self.io.report('rejected: grasp already active or ownership transfer pending')
            return
        problems = [self.io.readiness_problem()]
        if not self._controllers_ready():
            problems.append(self.controller_problem if not self.controllers_ok
                            else 'controller-manager status is stale')
        if any(problems):
            self.io.report('rejected: ' + '; '.join(problem for problem in problems if problem))
            return
        try:
            goal = prepare_goal(self.io, message)
            self.anchor, self.hold, self.targets = goal.anchor, goal.hold, goal.targets
            self.model = self.io.model
            self.cancelled = threading.Event()
            self.planning = self.worker.submit(plan_grasp, self.model, goal.seed, self.targets,
                                               goal.rover, self.settings, self.cancelled)
            self.io.report('planning: checking grasp and pre-grasp poses')
        except (TransformException, ValueError) as error:
            self.io.report(f'rejected: {error}')

    def _controllers_ready(self):
        age = time.monotonic() - self.controllers_at
        return self.controllers_ok and age < self.settings['controller_timeout_s']

    def _discover(self):
        if self.controller_future is not None or not self.controllers.service_is_ready():
            return
        self.controller_future = self.controllers.call_async(ListControllers.Request())
        self.controller_future.add_done_callback(self._listed)

    def _listed(self, future):
        self.controller_future = None
        self.controllers_ok = False
        self.controller_problem = 'controller-manager list_controllers request failed'
        if future.exception() is None:
            active = {controller.name for controller in future.result().controller
                      if controller.state == 'active'}
            missing = {self.cartesian_controller, self.gripper_controller} - active
            self.controllers_ok = not missing
            self.controller_problem = ('controllers not active: ' + ', '.join(sorted(missing))
                                       if missing else None)
            self.controllers_at = time.monotonic()

    def _cancel(self, request, response):
        self._finish('cancelled: grasp stopped; current arm pose and gripper width retained')
        response.success = True
        response.message = 'Cancellation requested; ownership release pending'
        return response

    def _transfer(self, acquire):
        if not self.ownership.service_is_ready():
            if acquire:
                self._finish('failed: keyboard ownership service unavailable')
            return
        self.ownership_sent = time.monotonic()
        self.ownership_future = self.ownership.call_async(SetBool.Request(data=acquire))
        self.ownership_future.add_done_callback(lambda future: self._transferred(future, acquire))

    def _transferred(self, future, acquire):
        self.ownership_future = None
        if future.cancelled() or future.exception() is not None:
            self._finish('failed: command ownership service failed')
            return
        response = future.result()
        if not acquire:
            self.owned, self.releasing = False, False
            return
        if not response.success:
            self._finish(f'rejected: {response.message}')
            return
        self.owned = True
        self.renew_at = time.monotonic() + 0.4
        if self.cancelled.is_set() or self.releasing:
            self.releasing = True
        elif self.sequence is None:
            try:
                self._validate_active()
                self.hold = self.io.lookup(self.io.base, self.io.tool)
            except (TransformException, ValueError) as error:
                self._finish(f'failed: {error}')
                return
            self.sequence = GraspSequence(self.targets, self.settings, time.monotonic())
            self.io.command_width(self.settings['open_width_m'])

    def _tick(self):
        try:
            self._step()
        except (TransformException, ValueError) as error:
            self._finish(f'failed: {error}')

    def _step(self):
        now = time.monotonic()
        if (self.ownership_future is not None and not self.releasing
                and now - self.ownership_sent > self.settings['ownership_timeout_s']):
            # A late grant is still released by its completion callback.
            self.cancelled.set()
            self.releasing = True
            if self.sequence is not None:
                self._stop_motion()
                self.sequence = None
            self.io.report('failed: ownership acknowledgement timed out; awaiting release')
            return
        if self.releasing:
            if self.ownership_future is None:
                self._transfer(False)
            return
        if self.planning is not None:
            self._planning_step()
            return
        if self.sequence is None:
            return
        self._validate_active()
        if self.ownership_future is None and now >= self.renew_at:
            self._transfer(True)
            if self.sequence is None:
                return
        actual = self.io.lookup(self.io.base, self.io.tool)
        arm, width, result = self.sequence.advance(
            now, actual, self.io.telemetry, 2 * self.model.finger.lower)
        self.io.command_arm(self.hold if arm is None else arm)
        if width is not None:
            self.io.command_width(width)
        if self.sequence.stage != self.last_stage:
            self.last_stage = self.sequence.stage
            self.io.report(f'active: {self.last_stage}')
        if result:
            self._finish(result)

    def _planning_step(self):
        if not self.planning.done():
            return
        future, self.planning = self.planning, None
        if self.cancelled.is_set():
            return
        try:
            displacement = future.result()
        except (TimeoutError, ValueError) as error:
            self.io.report(f'planning failed: {error}; this does not prove unreachability')
            return
        self._validate_active()
        if displacement is not None:
            x, y, z = displacement
            self.io.report(
                f'reposition suggested in {self.io.rover}: '
                f'move <{x:.3f}, {y:.3f}, {z:.3f}> m; kinematic estimate only; '
                'resend the fixed-frame target after moving')
            return
        self._transfer(True)

    def _validate_active(self):
        if not self.io.ready() or self.io.model is not self.model or not self._controllers_ready():
            raise ValueError('feedback/model/controller unavailable or stale')
        movement = pose_error(self.io.lookup(self.io.fixed, self.io.base), self.anchor)
        if (np.linalg.norm(movement[:3]) > self.settings['position_tolerance_m']
                or np.linalg.norm(movement[3:]) > self.settings['orientation_tolerance_rad']):
            raise ValueError('rover moved; resend the fixed-frame target from its new pose')

    def _stop_motion(self):
        try:
            self.io.command_arm(self.io.lookup(self.io.base, self.io.tool))
            if (self.io.telemetry is not None and self.io.model is not None
                    and time.monotonic() - self.io.telemetry_time
                    <= self.settings['feedback_timeout_s']
                    and self.io.fresh_stamp(self.io.telemetry.header.stamp)):
                self.io.command_width(self.io.telemetry.opening_width_m)
        except (TransformException, ValueError) as error:
            self.get_logger().warning(f'Cannot update hold command: {error}')

    def _finish(self, message):
        self.cancelled.set()
        if self.owned:
            self._stop_motion()
        self.sequence = None
        self.last_stage = None
        self.releasing = self.owned or self.ownership_future is not None
        self.io.report(message)

    def destroy_node(self):
        if rclpy.ok():
            self._finish('cancelled: coordinator shutting down')
        self.cancelled.set()
        self.worker.shutdown(wait=True, cancel_futures=True)
        self.io.listener.unregister()
        return super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = GraspCoordinator()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
