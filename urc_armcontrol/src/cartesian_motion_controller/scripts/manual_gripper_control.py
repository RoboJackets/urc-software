"""Manual trajectory commands and on-demand gripper feedback for keyboard control."""

import math
import threading
import time
import xml.etree.ElementTree as ET

from builtin_interfaces.msg import Duration
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_msgs.msg import String
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
from urc_msgs.msg import GripperTelemetry


class ManualGripperControl:
    """Queue keyboard requests; publish only in the ROS executor thread."""

    def __init__(self, node):
        self.node = node
        self.lock = threading.Lock()
        self.pending_step = 0
        self.show_feedback = False
        self.feedback = None
        self.feedback_time = None
        self.target = None
        self.limits = None
        self.joint = node.declare_parameter('gripper_joint', 'left_finger_joint').value
        self.step = node.declare_parameter('gripper_width_step_m', 0.002).value
        self.duration = node.declare_parameter('gripper_command_duration_s', 0.2).value
        self.timeout = node.declare_parameter('gripper_feedback_timeout_s', 1.0).value
        for name, value in (
            ('gripper_width_step_m', self.step),
            ('gripper_command_duration_s', self.duration),
            ('gripper_feedback_timeout_s', self.timeout),
        ):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be finite and positive')
        command_topic = node.declare_parameter(
            'gripper_command_topic', '/gripper_controller/joint_trajectory').value
        telemetry_topic = node.declare_parameter(
            'gripper_telemetry_topic', '/gripper/telemetry').value
        description_topic = node.declare_parameter(
            'gripper_description_topic', '/robot_description').value
        self.publisher = node.create_publisher(JointTrajectory, command_topic, 10)
        self.subscription = node.create_subscription(
            GripperTelemetry, telemetry_topic, self._feedback, 10)
        self.description_subscription = node.create_subscription(
            String, description_topic, self._description,
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.timer = node.create_timer(0.05, self._process_requests)
        node.get_logger().info('Manual gripper: O opens, C closes, V shows telemetry.')

    def handle_key(self, key):
        if key not in ('o', 'c', 'v'):
            return False
        with self.lock:
            if key == 'v':
                self.show_feedback = True
            else:
                self.pending_step = max(
                    -10, min(10, self.pending_step + (1 if key == 'o' else -1)))
        return True

    def _feedback(self, message):
        values = (message.opening_width_m, message.opening_speed_mps)
        if not all(math.isfinite(value) for value in values):
            return
        self.feedback = message
        self.feedback_time = time.monotonic()

    def _description(self, message):
        try:
            root = ET.fromstring(message.data)
            joint = next((item for item in root.findall('joint')
                          if item.get('name') == self.joint), None)
            limit = joint.find('limit') if joint is not None else None
            if limit is None:
                raise ValueError(f'No limits for {self.joint}')
            lower, upper = float(limit.get('lower')), float(limit.get('upper'))
            if not all(math.isfinite(v) for v in (lower, upper)) or lower >= upper:
                raise ValueError('Invalid gripper limits')
            self.limits = (lower, upper)
        except (ET.ParseError, TypeError, ValueError) as error:
            self.limits = None
            self.node.get_logger().warning(f'Cannot read gripper limits: {error}')

    def _process_requests(self):
        if not self.node.grasp_control.manual_gripper_allowed():
            self.target = None
        with self.lock:
            step, show = self.pending_step, self.show_feedback
            self.pending_step, self.show_feedback = 0, False
        if not step and not show:
            return
        if self.feedback_time is None or time.monotonic() - self.feedback_time > self.timeout:
            self.target = None
            self.node.get_logger().warning('Gripper telemetry missing or stale; command ignored.')
            return
        if show:
            self._show_feedback()
        if step:
            if not self.node.grasp_control.manual_gripper_allowed():
                self.target = None
                self.node.get_logger().warning('Manual gripper commands require FK mode.')
                return
            self._command(step)

    def _command(self, step):
        if self.limits is None:
            self.node.get_logger().warning('Waiting for gripper joint limits; command ignored.')
            return
        if self.target is None:
            self.target = self.feedback.opening_width_m / 2.0
        lower, upper = self.limits
        # Telemetry reports full opening width; the controller commands one finger.
        self.target = max(lower, min(upper, self.target + step * self.step / 2.0))
        seconds = int(self.duration)
        point = JointTrajectoryPoint(
            positions=[self.target],
            time_from_start=Duration(
                sec=seconds, nanosec=int((self.duration - seconds) * 1e9)))
        self.publisher.publish(JointTrajectory(joint_names=[self.joint], points=[point]))
        self.node.get_logger().info(f'Gripper target width: {2 * self.target:.3f} m')

    def _show_feedback(self):
        data = self.feedback
        self.node.get_logger().info(
            f'Gripper width={data.opening_width_m:.4f} m, '
            f'speed={data.opening_speed_mps:.4f} m/s; '
            f'force L/R={data.left_force_n:.2f}/{data.right_force_n:.2f} N; '
            f'pressure L/R={data.left_pressure_pa:.1f}/{data.right_pressure_pa:.1f} Pa, '
            f'combined={data.combined_pressure_pa:.1f} Pa')
