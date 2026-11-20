#!/usr/bin/env python3
"""Keyboard arm and gripper control with IK jogging and exact-point entry."""

from functools import partial
import math
import os
import select
import sys
import termios
import threading
import time
import tty
import xml.etree.ElementTree as ET

from controller_manager_msgs.srv import ListControllers, SwitchController
from geometry_msgs.msg import PointStamped, PoseStamped
import numpy as np
import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from rclpy.time import Time
from scipy.spatial.transform import Rotation as R
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import SetBool, Trigger
from tf2_ros import Buffer, TransformException, TransformListener
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint

from arm_reachability import joint_feedback_within_limits
from manual_gripper_control import ManualGripperControl


TRANSLATION_STEP = 0.005
ROTATION_STEP = 0.03
JOINT_STEP = 0.05
PUBLISH_RATE = 50.0
JOINT_POINT_TIME = 0.2
MODE_CARTESIAN = 'cartesian_motion_controller'
MODE_JOINT = 'joint_trajectory_controller'
HOME_POSITION = np.array([0.0, 0.0, 0.3])
HOME_ORIENTATION = R.identity()
JOINT_NAMES = ['joint1', 'joint2', 'joint3', 'joint4', 'joint5']
IK_BINDINGS = {
    'w': ('x', 1), 's': ('x', -1), 'a': ('y', 1), 'd': ('y', -1),
    'q': ('z', 1), 'e': ('z', -1), 't': ('pitch', 1), 'g': ('pitch', -1),
    'f': ('yaw', 1), 'h': ('yaw', -1),
}
FK_BINDINGS = {
    'w': ('joint1', 1), 's': ('joint1', -1),
    'a': ('joint2', 1), 'd': ('joint2', -1),
    'q': ('joint3', 1), 'e': ('joint3', -1),
    't': ('joint4', 1), 'g': ('joint4', -1),
    'f': ('joint5', 1), 'h': ('joint5', -1),
}
HELP_IK = """
=== IK / JOG MODE ===
w/s: X   a/d: Y   q/e: Z   t/g: pitch   f/h: yaw
r: home   m: switch to FK   p: exact-point mode   v: gripper telemetry   Ctrl+C: quit
"""
HELP_FK = """
=== FK MODE ===
w/s: joint1   a/d: joint2   q/e: joint3   t/g: joint4   f/h: joint5
r: home   m: switch to IK   o/c: open/close gripper   v: telemetry   Ctrl+C: quit
"""


HELP_POINT = """
=== IK / POINT MODE ===
Enter: enter x y z [frame] in meters; preserve the current target orientation
       or grasp x y z [frame] to approach and close using the grasp coordinator
p: jog mode   m: switch to FK   v: gripper telemetry   Ctrl+C: quit
While entering: Enter submits, Esc cancels, Backspace edits. Jog keys are disabled.
"""


def parse_point_target(text, default_frame):
    fields = text.replace(',', ' ').split()
    grasp = bool(fields and fields[0].lower() == 'grasp')
    if grasp:
        fields = fields[1:]
    if len(fields) not in (3, 4):
        raise ValueError('Use x y z [frame] or grasp x y z [frame], in meters')
    coordinates = tuple(float(value) for value in fields[:3])
    if not all(math.isfinite(value) for value in coordinates):
        raise ValueError('Point coordinates must be finite')
    return coordinates, fields[3] if len(fields) == 4 else default_frame, grasp


class TerminalKeyReader:
    """Retain incomplete escape sequences so their final letters cannot become commands."""

    def __init__(self):
        self.escape = bytearray()
        self.escape_deadline = 0.0
        self.after_escape = False

    def read(self, timeout=0.1):
        descriptor = sys.stdin.fileno()
        previous = termios.tcgetattr(descriptor)
        deadline = time.monotonic() + timeout
        try:
            tty.setcbreak(descriptor, termios.TCSANOW)
            while time.monotonic() < deadline:
                readable, _, _ = select.select([sys.stdin], [], [], min(0.02, timeout))
                if not readable:
                    if self.escape == b'\x1b' and time.monotonic() > self.escape_deadline:
                        self.escape.clear()
                        self.after_escape = True
                        return '\x1b'
                    continue
                data = os.read(descriptor, 1)
                if not data:
                    return ''
                if data == b'\x03':
                    self.escape.clear()
                    return '\x03'
                if self.after_escape:
                    self.after_escape = False
                    if data in (b'[', b'O', b']'):
                        self.escape = bytearray(b'\x1b' + data)
                        continue
                if self.escape:
                    self._consume_escape(data)
                    continue
                if data == b'\x1b':
                    self.escape = bytearray(data)
                    self.escape_deadline = time.monotonic() + 0.03
                    continue
                return data.decode('utf-8', errors='replace')
            return None
        finally:
            termios.tcsetattr(descriptor, termios.TCSADRAIN, previous)

    def _consume_escape(self, data):
        self.escape.extend(data)
        if len(self.escape) == 2 and data not in (b'[', b'O', b']'):
            self.escape.clear()
        elif len(self.escape) > 2:
            osc = self.escape[1] == ord(']')
            if ((not osc and 0x40 <= data[0] <= 0x7e)
                    or (osc and (data == b'\x07' or self.escape[-2:] == b'\x1b\\'))):
                self.escape.clear()
            elif len(self.escape) > 64:
                del self.escape[2:-2]


def get_key(timeout=0.1, reader=None):
    return (reader if reader is not None else TerminalKeyReader()).read(timeout)


class KeyboardGraspControl:
    def __init__(self, node):
        self.node = node
        self.owned = False
        self.deadline = 0.0
        self.next_cancel = 0.0
        self.lease = node._positive_parameter('grasp_lease_s', 3.0)
        service = node.declare_parameter('grasp_ownership_service', '/arm/grasp_control').value
        cancel = node.declare_parameter('grasp_cancel_service', '/grasp/cancel').value
        self.service = node.create_service(SetBool, service, self._request)
        self.cancel = node.create_client(Trigger, cancel)

    def _request(self, request, response):
        node = self.node
        with node._lock:
            ready = (node._running and node._controller_mode == 'cartesian_motion_controller'
                     and not node._switch_in_progress and not node._switch_pending
                     and node._target_seeded and node._feedback_ready_locked())
            if request.data and not ready:
                response.message = 'Select IK mode and wait for fresh arm feedback first'
                return response
            if request.data:
                self.owned = True
                node._point_goal = None
                node._point_request = None
                node._point_text = None
                self.deadline = time.monotonic() + self.lease
            elif self.owned:
                self._release_locked()
        response.success = True
        response.message = ('Grasp ownership granted' if request.data
                            else 'Keyboard ownership restored')
        return response

    def _release_locked(self):
        self.owned = False
        self.node._target_seeded = False
        self.node._joint_command_pending = False

    def poll(self):
        node = self.node
        with node._lock:
            if self.owned and time.monotonic() > self.deadline:
                self._release_locked()
            owned, switching = self.owned, node._switch_pending
        if owned and switching and time.monotonic() >= self.next_cancel:
            self.next_cancel = time.monotonic() + 0.5
            if self.cancel.service_is_ready():
                self.cancel.call_async(Trigger.Request())
        return owned

    def manual_gripper_allowed(self):
        with self.node._lock:
            return (not self.owned and self.node._controller_mode == 'joint_trajectory_controller'
                    and not self.node._switch_in_progress and not self.node._switch_pending)


class KeyboardArmController(Node):
    """The keyboard and executor share targets under a lock; ROS calls use snapshots."""

    def __init__(self, gripper_factory=None):
        super().__init__('keyboard_arm_controller')
        # rclpy declares this before user parameters; redeclare to retain explicit overrides.
        self.undeclare_parameter('use_sim_time')
        self.declare_parameter('use_sim_time', True)
        self._declare_parameters()
        self._lock = threading.Lock()
        self._running = True
        self.position = HOME_POSITION.copy()
        self.orientation = HOME_ORIENTATION
        self._current_joint_values = {}
        self._joint_received_at = {}
        self._joint_limits = {}
        self._joint_stamp = None
        self._target_joint_values = dict.fromkeys(JOINT_NAMES, 0.0)
        self._target_seeded = False
        self._joint_command_pending = False
        self._controller_mode = None
        self._mode_before_switch = None
        self._switch_pending = False
        self._switch_in_progress = False
        self._next_discovery_at = 0.0
        self._target_wait_reason = 'Waiting for arm feedback.'
        self._initialize_point_input()
        self._create_ros_interfaces()
        self._key_reader = TerminalKeyReader()
        self.grasp_control = KeyboardGraspControl(self)
        self.gripper = (gripper_factory or ManualGripperControl)(self)
        self._kb_thread = threading.Thread(target=self._poll_keyboard, daemon=True)
        self.timer = self.create_timer(1.0 / self.publish_rate, self._publish)
        self._kb_thread.start()
        self.get_logger().info('Waiting for the active arm controller and fresh feedback.')

    def _declare_parameters(self):
        self.translation_step = self._positive_parameter('translation_step_m', TRANSLATION_STEP)
        self.rotation_step = self._positive_parameter('rotation_step_rad', ROTATION_STEP)
        self.joint_step = self._positive_parameter('joint_step', JOINT_STEP)
        self.publish_rate = self._positive_parameter('publish_rate_hz', PUBLISH_RATE)
        self.point_time = self._positive_parameter('joint_command_duration_s', JOINT_POINT_TIME)
        self.feedback_timeout = self._positive_parameter('feedback_timeout_s', 1.0)
        self.point_reached_tolerance = self._positive_parameter('point_reached_tolerance_m', 0.01)
        self.max_cartesian_jump = self._positive_parameter('max_cartesian_jump_m', 0.25)
        self.max_home_rotation = self._positive_parameter('max_home_rotation_rad', 0.5)
        self.max_joint_home_jump = self.declare_parameter(
            'max_joint_home_jump', [0.025, 0.25, 0.25, 0.25, 0.25]).value
        if (len(self.max_joint_home_jump) != len(JOINT_NAMES)
                or not all(math.isfinite(value) and value > 0
                           for value in self.max_joint_home_jump)):
            raise ValueError('max_joint_home_jump requires five finite positive values')
        self.base_frame = self.declare_parameter('base_frame', 'arm_base_link').value
        self.tool_frame = self.declare_parameter('tool_frame', 'tool0').value
        self.point_frame = self.declare_parameter('point_frame', 'world').value
        self.world_frame = self.declare_parameter('world_frame', 'world').value
        self.rover_frame = self.declare_parameter('rover_frame', 'base_link').value
        for name in ('point_frame', 'world_frame', 'rover_frame'):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f'{name} must be a nonempty frame name')
        self.manager = self.declare_parameter('controller_manager', '/controller_manager').value
        self.joint_states_topic = self.declare_parameter(
            'joint_states_topic', '/joint_states').value
        self.description_topic = self.declare_parameter(
            'description_topic', '/robot_description').value

    def _positive_parameter(self, name, default):
        value = self.declare_parameter(name, default).value
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f'{name} must be finite and positive')
        return value

    def _create_ros_interfaces(self):
        cartesian_topic = self.declare_parameter(
            'cartesian_command_topic', '/cartesian_motion_controller/target_frame').value
        joint_topic = self.declare_parameter(
            'joint_command_topic', '/joint_trajectory_controller/joint_trajectory').value
        self.cartesian_pub = self.create_publisher(PoseStamped, cartesian_topic, 1)
        self.joint_pub = self.create_publisher(JointTrajectory, joint_topic, 1)
        grasp_topic = self.declare_parameter('grasp_point_topic', '/grasp/point').value
        status_topic = self.declare_parameter('grasp_status_topic', '/grasp/status').value
        self.grasp_point_pub = self.create_publisher(PointStamped, grasp_topic, 1)
        self.grasp_status_sub = self.create_subscription(
            String, status_topic, lambda message: self.get_logger().info(
                f'Grasp: {message.data}'), 10)
        self.joint_state_sub = self.create_subscription(
            JointState, self.joint_states_topic,
            self._joint_state_callback, qos_profile_sensor_data)
        self.description_sub = self.create_subscription(
            String, self.description_topic,
            self._description_callback,
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.switch_client = self.create_client(
            SwitchController, self.manager.rstrip('/') + '/switch_controller')
        self.list_client = self.create_client(
            ListControllers, self.manager.rstrip('/') + '/list_controllers')
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

    def _description_callback(self, message):
        try:
            limits = {}
            for joint in ET.fromstring(message.data).findall('joint'):
                name = joint.get('name')
                if name not in JOINT_NAMES:
                    continue
                limit = joint.find('limit')
                if limit is None:
                    raise ValueError(f'Missing limits for {name}')
                lower, upper = float(limit.get('lower')), float(limit.get('upper'))
                if not all(math.isfinite(value) for value in (lower, upper)) or lower >= upper:
                    raise ValueError(f'Invalid limits for {name}')
                limits[name] = (lower, upper)
            if set(limits) != set(JOINT_NAMES):
                raise ValueError('Missing arm joint limits')
            with self._lock:
                self._joint_limits = limits
        except (ET.ParseError, TypeError, ValueError) as error:
            self.get_logger().warning(f'Could not read arm joint limits: {error}')

    def _joint_state_callback(self, message):
        if (len(message.name) != len(message.position)
                or len(set(message.name)) != len(message.name)):
            return
        values = {name: value for name, value in zip(message.name, message.position)
                  if name in JOINT_NAMES}
        if not values or not all(math.isfinite(value) for value in values.values()):
            return
        with self._lock:
            self._current_joint_values.update(values)
            self._joint_received_at.update(dict.fromkeys(values, time.monotonic()))
            self._joint_stamp = message.header.stamp.sec + message.header.stamp.nanosec * 1e-9

    def _feedback_ready_locked(self):
        """Caller holds _lock so every joint is checked against one feedback snapshot."""
        return self._feedback_problem_locked() is None

    def _feedback_problem_locked(self):
        now = time.monotonic()
        for name in JOINT_NAMES:
            if name not in self._joint_limits:
                return f'Missing URDF limit for {name}; waiting on {self.description_topic}.'
            if name not in self._joint_received_at:
                return f'Missing joint feedback for {name}; waiting on {self.joint_states_topic}.'
            age = now - self._joint_received_at[name]
            if not 0 <= age <= self.feedback_timeout:
                return (f'Stale feedback for {name}: age={age:.3f}s, '
                        f'timeout={self.feedback_timeout:.3f}s.')
            lower, upper = self._joint_limits[name]
            position = self._current_joint_values[name]
            if not joint_feedback_within_limits(position, lower, upper):
                excess = max(lower - position, position - upper)
                return (f'{name} position {position:.9g} is outside URDF limits '
                        f'[{lower:.9g}, {upper:.9g}] (excess={excess:.6g}).')
        return None

    def _poll_keyboard(self):
        try:
            while True:
                with self._lock:
                    if not self._running:
                        return
                key = get_key(reader=self._key_reader)
                if key is None:
                    continue
                if key in ('', '\x03'):
                    return
                if self._handle_point_input(key):
                    continue
                key = key.lower()
                if self.gripper is not None and self.gripper.handle_key(key):
                    continue
                if not self._handle_arm_key(key):
                    with self._lock:
                        problem = self._feedback_problem_locked()
                        if self.grasp_control.owned:
                            problem = 'Grasp owns the arm; M cancels and switches to FK.'
                        elif (self._controller_mode == MODE_CARTESIAN
                              and self._ik_input_mode == 'point'):
                            problem = 'Point mode: Enter types a target; P restores jogging.'
                    reason = problem or 'Controller switching or target initialization pending.'
                    self.get_logger().warning(
                        f'Arm command ignored: {reason} Retaining the last target.',
                        throttle_duration_sec=2.0)
        except (OSError, ValueError, termios.error) as error:
            self.get_logger().error(f'Keyboard input closed: {error}')
        finally:
            with self._lock:
                self._running = False

    def _handle_arm_key(self, key):
        if key not in IK_BINDINGS and key not in ('m', 'r', 'p', '\r', '\n'):
            return True
        if key in ('\r', '\n'):
            return self._start_point_entry()
        if key == 'r':
            return self._reset_home()
        with self._lock:
            if self.grasp_control.owned:
                if key == 'm':
                    self._point_request = None
                    self._switch_pending = True
                    return True
                return False
            if (not self._target_seeded or self._switch_pending or self._switch_in_progress
                    or self._controller_mode is None or not self._feedback_ready_locked()):
                return False
            if key == 'm':
                self._point_goal = None
                self._point_request = None
                self._switch_pending = True
            elif key == 'p':
                if self._controller_mode != MODE_CARTESIAN:
                    return False
                self._ik_input_mode = 'point' if self._ik_input_mode == 'jog' else 'jog'
                self._point_request = None
                self._help_pending = True
            elif self._controller_mode == MODE_CARTESIAN and self._ik_input_mode == 'point':
                return False
            elif self._controller_mode == MODE_CARTESIAN:
                self._move_cartesian(key)
            else:
                name, direction = FK_BINDINGS[key]
                self._target_joint_values[name] = float(np.clip(
                    self._target_joint_values[name] + direction * self.joint_step,
                    *self._joint_limits[name]))
                self._joint_command_pending = True
            if self._controller_mode == MODE_CARTESIAN and key in (*IK_BINDINGS, 'r'):
                self._cartesian_confirmation_pending = True
        return True

    def _reset_home(self):
        with self._lock:
            if (self.grasp_control.owned or self._switch_pending or self._switch_in_progress
                    or self._controller_mode is None or not self._target_seeded
                    or not self._feedback_ready_locked()):
                return False
            mode = self._controller_mode
            if mode == MODE_CARTESIAN and self._ik_input_mode == 'point':
                return False
            joints = [self._current_joint_values[name] for name in JOINT_NAMES]
            targets = [float(np.clip(0.0, *self._joint_limits[name])) for name in JOINT_NAMES]
        try:
            if mode == MODE_CARTESIAN:
                self._validate_home_target(HOME_POSITION, HOME_ORIENTATION)
            elif any(abs(target - current) > limit for target, current, limit
                     in zip(targets, joints, self.max_joint_home_jump)):
                raise ValueError('FK home jump exceeds max_joint_home_jump; jog closer first')
        except (ValueError, TransformException) as error:
            self.get_logger().warning(f'Home ignored: {error}')
            return False
        with self._lock:
            if (self._controller_mode != mode or self.grasp_control.owned
                    or self._switch_pending or self._switch_in_progress
                    or not self._target_seeded or not self._feedback_ready_locked()):
                return False
            self._point_goal = None
            if mode == MODE_CARTESIAN:
                self.position, self.orientation = HOME_POSITION.copy(), HOME_ORIENTATION
                self._cartesian_confirmation_pending = True
            else:
                self._target_joint_values = dict(zip(JOINT_NAMES, targets))
                self._joint_command_pending = True
        return True

    def _validate_home_target(self, position, orientation):
        with self._lock:
            problem = self._feedback_problem_locked()
            joint_stamp = self._joint_stamp
        if problem:
            raise ValueError(problem)
        measured = self.tf_buffer.lookup_transform(self.base_frame, self.tool_frame, Time())
        self._validate_transform_time(measured, 'Measured tool transform')
        stamp = measured.header.stamp.sec + measured.header.stamp.nanosec * 1e-9
        if abs(stamp - joint_stamp) > self.feedback_timeout:
            raise ValueError('Measured tool TF and joint timestamps differ')
        p, q = measured.transform.translation, measured.transform.rotation
        values = [p.x, p.y, p.z, q.x, q.y, q.z, q.w]
        if not np.isfinite(values).all() or np.linalg.norm(values[3:]) < 1e-9:
            raise ValueError('Measured tool pose is invalid')
        distance = np.linalg.norm(np.asarray(position) - values[:3])
        if not math.isfinite(distance) or distance > self.max_cartesian_jump:
            raise ValueError(f'Target is {distance:.3f} m from measured tool; '
                             f'max_cartesian_jump_m={self.max_cartesian_jump:.3f}')
        if orientation is not None:
            angle = (orientation * R.from_quat(values[3:]).inv()).magnitude()
            if angle > self.max_home_rotation:
                raise ValueError('Home rotation exceeds max_home_rotation_rad; jog closer first')

    def _initialize_point_input(self):
        self._point_goal = None
        self._ik_input_mode = 'jog'
        self._cartesian_confirmation_pending = False
        self._point_text = None
        self._point_overflow = False
        self._point_request = None
        self._help_pending = False

    def _print_mode_help(self):
        with self._lock:
            mode, input_mode = self._controller_mode, self._ik_input_mode
        print(HELP_FK if mode == MODE_JOINT else (
            HELP_POINT if input_mode == 'point' else HELP_IK))
        if mode == MODE_CARTESIAN and input_mode == 'point':
            self._report_point_references()

    def _report_point_references(self):
        for label, frame in (('Rover', self.rover_frame), ('Tool', self.tool_frame)):
            try:
                transform = self.tf_buffer.lookup_transform(self.world_frame, frame, Time())
                self._validate_transform_time(transform, f'{label} world transform')
                position = transform.transform.translation
                if not all(math.isfinite(value) for value in (position.x, position.y, position.z)):
                    raise ValueError(f'{label} world position is not finite')
            except (TransformException, ValueError) as error:
                self.get_logger().warning(
                    f'{label} reference unavailable [{self.world_frame} <- {frame}]: {error}')
                continue
            self.get_logger().info(
                f'{label} world position [{self.world_frame}] ({frame} origin): '
                f'x={position.x:.3f} y={position.y:.3f} z={position.z:.3f} m')

    def _start_point_entry(self):
        with self._lock:
            if self._controller_mode != MODE_CARTESIAN or self._ik_input_mode != 'point':
                return True
            if (self.grasp_control.owned or self._switch_pending or self._switch_in_progress
                    or not self._target_seeded or not self._feedback_ready_locked()):
                return False
            self._point_text = ''
            self._point_overflow = False
        print(f'Point [{self.point_frame}, meters]> ', end='', flush=True)
        return True

    def _handle_point_input(self, key):
        output, submitted = '', None
        with self._lock:
            if self._point_text is None:
                return False
            if self.grasp_control.owned or self._switch_pending or self._switch_in_progress:
                self._point_text = None
                output = '\nPoint entry cancelled: control ownership or mode changed.\n'
            elif key == '\x1b':
                self._point_text = None
                output = '\nPoint entry cancelled; retaining the current target.\n'
            elif key in ('\r', '\n'):
                submitted = '' if self._point_overflow else self._point_text
                self._point_text = None
                output = '\n'
            elif key in ('\x7f', '\b'):
                if self._point_text:
                    self._point_text = self._point_text[:-1]
                    output = '\b \b'
            elif key.isprintable():
                if len(self._point_text) < 160 and not self._point_overflow:
                    self._point_text += key
                    output = key
                else:
                    self._point_overflow = True
        print(output, end='', flush=True)
        if submitted is not None:
            self._queue_point_target(submitted)
        return True

    def _queue_point_target(self, text):
        try:
            request = parse_point_target(text, self.point_frame)
        except ValueError as error:
            self.get_logger().warning(f'Point ignored: {error}')
            return
        with self._lock:
            if (not self.grasp_control.owned and not self._switch_pending
                    and not self._switch_in_progress):
                self._point_request = request

    def _process_point_request(self):
        with self._lock:
            request, self._point_request = self._point_request, None
            ready = (self._controller_mode == MODE_CARTESIAN and self._ik_input_mode == 'point'
                     and not self.grasp_control.owned and not self._switch_pending
                     and not self._switch_in_progress and self._feedback_ready_locked())
        if request is None:
            return
        if not ready:
            self.get_logger().warning('Point ignored: IK point mode and fresh feedback required.')
            return
        self._report_point_references()
        coordinates, frame, grasp = request
        if grasp:
            if not self.grasp_point_pub.get_subscription_count():
                self.get_logger().warning(
                    'Start grasp.launch.py for automatic grasping (grasp x y z); '
                    'manual O/C gripper controls require FK mode.')
                return
            message = PointStamped()
            message.header.frame_id = frame
            message.point.x, message.point.y, message.point.z = coordinates
            with self._lock:
                self._point_goal = None
            self.grasp_point_pub.publish(message)
            self.get_logger().info(f'Grasp point sent: {coordinates} m in {frame}.')
            return
        try:
            position = self._resolve_point(coordinates, frame)
        except (TransformException, ValueError) as error:
            self.get_logger().warning(f'Point ignored: {error}')
            return
        with self._lock:
            self.position = position
            self._point_goal = (position.copy(), coordinates, frame)
            self._cartesian_confirmation_pending = True

    def _validate_transform_time(self, transform, description):
        stamp = transform.header.stamp
        if not (stamp.sec or stamp.nanosec):
            return
        now = self.get_clock().now().to_msg()
        now_seconds = now.sec + now.nanosec * 1e-9
        stamp_seconds = stamp.sec + stamp.nanosec * 1e-9
        age = now_seconds - stamp_seconds
        if not 0 <= age <= self.feedback_timeout:
            state = 'in the future' if age < 0 else 'stale'
            raise ValueError(
                f'{description} is {state}: age={age:.6f}s, '
                f'node_time={now_seconds:.6f}, tf_time={stamp_seconds:.6f}, '
                f'timeout={self.feedback_timeout:.3f}s. '
                'For simulation, run the keyboard with --ros-args -p use_sim_time:=true; '
                'if clocks match, check that ground-truth TF is updating')

    def _resolve_point(self, coordinates, frame):
        position = np.array(coordinates)
        if frame != self.base_frame:
            transform = self.tf_buffer.lookup_transform(self.base_frame, frame, Time())
            self._validate_transform_time(transform, 'Point transform')
            translation = transform.transform.translation
            rotation = transform.transform.rotation
            position = R.from_quat([rotation.x, rotation.y, rotation.z, rotation.w]).apply(
                position) + [translation.x, translation.y, translation.z]
        if not np.isfinite(position).all():
            raise ValueError('Transformed point is not finite')
        return position

    def _move_cartesian(self, key):
        self._point_goal = None
        axis, direction = IK_BINDINGS[key]
        if axis in ('x', 'y', 'z'):
            self.position[('x', 'y', 'z').index(axis)] += direction * self.translation_step
            return
        rotation_axis = 'y' if axis == 'pitch' else 'z'
        self.orientation = self.orientation * R.from_euler(
            rotation_axis, direction * self.rotation_step)

    def _discover_controller(self):
        if time.monotonic() < self._next_discovery_at or not self.list_client.service_is_ready():
            return
        with self._lock:
            if self._switch_in_progress:
                return
            self._switch_in_progress = True
            self._next_discovery_at = time.monotonic() + 1.0
        future = self.list_client.call_async(ListControllers.Request())
        future.add_done_callback(self._controllers_listed)

    def _controllers_listed(self, future):
        active = []
        if future.exception() is not None:
            self.get_logger().error(f'Controller discovery failed: {future.exception()}')
        else:
            active = [controller.name for controller in future.result().controller
                      if controller.name in (MODE_CARTESIAN, MODE_JOINT)
                      and controller.state == 'active']
        with self._lock:
            self._switch_in_progress = False
            if len(active) == 1:
                self._controller_mode = active[0]
                if active[0] != self._mode_before_switch:
                    self._target_seeded = False
                elif active[0] == MODE_JOINT and self._target_seeded:
                    self._joint_command_pending = True
        if len(active) != 1:
            self.get_logger().warning(
                'Exactly one arm controller must be active; keyboard movement blocked.',
                throttle_duration_sec=2.0)
        else:
            self._print_mode_help()

    def switch_controller(self):
        with self._lock:
            mode = self._controller_mode
            if self._switch_in_progress or mode is None:
                return
        destination = MODE_JOINT if mode == MODE_CARTESIAN else MODE_CARTESIAN
        self._do_switch(activate=[destination], deactivate=[mode])

    def _do_switch(self, activate, deactivate):
        if not self.switch_client.service_is_ready():
            with self._lock:
                self._switch_pending = False
            self.get_logger().error('Controller switch unavailable; retaining the last target.')
            return
        request = SwitchController.Request()
        request.activate_controllers = activate
        request.deactivate_controllers = deactivate
        request.strictness = SwitchController.Request.STRICT
        request.activate_asap = True
        request.timeout.sec = 5
        with self._lock:
            self._switch_in_progress = True
            self._switch_pending = False
            self._mode_before_switch = self._controller_mode
        future = self.switch_client.call_async(request)
        future.add_done_callback(partial(self._switch_done, destination=activate[0]))

    def _switch_done(self, future, destination):
        response = future.result() if future.exception() is None else None
        succeeded = response is not None and response.ok
        with self._lock:
            self._switch_in_progress = False
            if succeeded:
                self._controller_mode = destination
                self._target_seeded = False
                self._joint_command_pending = False
                self._point_request = None
                self._point_text = None
            else:
                # A failed switch can leave either controller active; rediscover before publishing.
                self._controller_mode = None
        if succeeded:
            self.get_logger().info(f'Switched to: {destination}')
            self._print_mode_help()
        else:
            self.get_logger().error(
                f'Switch failed ({future.exception() or "rejected"}); '
                'checking the active controller before resuming.')

    def _seed_target_joint_values(self):
        with self._lock:
            problem = self._feedback_problem_locked()
            if problem is not None:
                self._target_wait_reason = problem
                return False
            self._target_joint_values = {
                name: float(np.clip(self._current_joint_values[name], *self._joint_limits[name]))
                for name in JOINT_NAMES}
            self._target_seeded = True
            self._joint_command_pending = True
        return True

    def _seed_cartesian_target(self):
        with self._lock:
            problem = self._feedback_problem_locked()
        if problem is not None:
            self._target_wait_reason = problem
            return False
        try:
            transform = self.tf_buffer.lookup_transform(self.base_frame, self.tool_frame, Time())
        except TransformException as error:
            self._target_wait_reason = (
                f'Cannot get TF {self.base_frame} <- {self.tool_frame}: {error}')
            return False
        translation, rotation = transform.transform.translation, transform.transform.rotation
        position = np.array([translation.x, translation.y, translation.z])
        quaternion = [rotation.x, rotation.y, rotation.z, rotation.w]
        if not all(math.isfinite(value) for value in (*position, *quaternion)):
            self._target_wait_reason = 'Tool transform contains non-finite values.'
            return False
        if np.linalg.norm(quaternion) < 1e-9:
            self._target_wait_reason = 'Tool transform contains a zero-length quaternion.'
            return False
        stamp = transform.header.stamp.sec + transform.header.stamp.nanosec * 1e-9
        with self._lock:
            problem = self._feedback_problem_locked()
            if problem is not None:
                self._target_wait_reason = problem
                return False
            stamp_difference = abs(stamp - self._joint_stamp)
            if stamp_difference > self.feedback_timeout:
                self._target_wait_reason = (
                    f'TF and joint timestamps differ by {stamp_difference:.3f}s '
                    f'(TF={stamp:.6f}, joints={self._joint_stamp:.6f}).')
                return False
            self._point_goal = None
            self.position, self.orientation = position, R.from_quat(quaternion)
            self._target_seeded = True
        return True

    def _publish(self):
        with self._lock:
            help_pending, self._help_pending = self._help_pending, False
        if help_pending:
            self._print_mode_help()
        if self.grasp_control.poll() and self._running:
            return
        with self._lock:
            running, mode = self._running, self._controller_mode
            switching, seeded = self._switch_in_progress, self._target_seeded
            switch_pending = self._switch_pending
        if not running:
            rclpy.try_shutdown()
            return
        if mode is None:
            self._discover_controller()
            return
        if switching:
            return
        if not seeded:
            seeded = (self._seed_target_joint_values() if mode == MODE_JOINT
                      else self._seed_cartesian_target())
            if not seeded:
                self.get_logger().warning(
                    f'Arm not ready: {self._target_wait_reason}',
                    throttle_duration_sec=2.0)
                return
            self.get_logger().info('Keyboard ready; holding the measured arm position.')
        if switch_pending:
            self.switch_controller()
            return
        if mode == MODE_CARTESIAN:
            self._process_point_request()
            self._publish_cartesian()
        else:
            self._publish_joint()

    def _publish_cartesian(self):
        with self._lock:
            problem = self._feedback_problem_locked()
            if problem is not None:
                self._target_seeded = False
                self._point_request = None
                self._cartesian_confirmation_pending = False
                self._point_goal = None
        if problem is not None:
            self.get_logger().warning(
                f'Cartesian publishing paused: {problem}; waiting to reseed from feedback.',
                throttle_duration_sec=2.0)
            return
        with self._lock:
            position, quaternion = self.position.copy(), self.orientation.as_quat()
            confirm, self._cartesian_confirmation_pending = (
                self._cartesian_confirmation_pending, False)
        message = PoseStamped()
        message.header.stamp = self.get_clock().now().to_msg()
        message.header.frame_id = self.base_frame
        message.pose.position.x, message.pose.position.y, message.pose.position.z = map(
            float, position)
        orientation = message.pose.orientation
        orientation.x, orientation.y, orientation.z, orientation.w = map(float, quaternion)
        self.cartesian_pub.publish(message)
        if confirm:
            roll, pitch, yaw = R.from_quat(quaternion).as_euler('xyz', degrees=True)
            self.get_logger().info(
                f'IK sent [{self.base_frame}]: '
                f'pos x={position[0]:.3f} y={position[1]:.3f} z={position[2]:.3f} m; '
                f'orientation roll={roll:.1f} pitch={pitch:.1f} yaw={yaw:.1f} deg')

        self._report_point_reached()

    def _report_point_reached(self):
        with self._lock:
            goal = self._point_goal
            joint_stamp = self._joint_stamp
        if goal is None:
            return
        try:
            measured = self.tf_buffer.lookup_transform(self.base_frame, self.tool_frame, Time())
            self._validate_transform_time(measured, 'Measured tool transform')
        except (TransformException, ValueError):
            return
        stamp = measured.header.stamp.sec + measured.header.stamp.nanosec * 1e-9
        if abs(stamp - joint_stamp) > self.feedback_timeout:
            return
        p = measured.transform.translation
        error = float(np.linalg.norm(np.array([p.x, p.y, p.z]) - goal[0]))
        if not math.isfinite(error) or error > self.point_reached_tolerance:
            return
        with self._lock:
            if (self._point_goal is not goal or not self._target_seeded
                    or self._controller_mode != MODE_CARTESIAN or self.grasp_control.owned
                    or self._switch_pending or self._switch_in_progress
                    or not self._feedback_ready_locked()):
                return
            self._point_goal = None
        _, coordinates, frame = goal
        self.get_logger().info(
            f'Done! IK point reached [{frame}]: x={coordinates[0]:.3f} '
            f'y={coordinates[1]:.3f} z={coordinates[2]:.3f} m '
            f'(position error {error:.3f} m).')

    def _publish_joint(self):
        with self._lock:
            if not self._joint_command_pending:
                return
            positions = [self._target_joint_values[name] for name in JOINT_NAMES]
            self._joint_command_pending = False
        # Replacing the same trajectory each timer tick keeps moving its endpoint into the future.
        point = JointTrajectoryPoint(positions=positions, velocities=[0.0] * len(JOINT_NAMES))
        nanoseconds = int(self.point_time * 1e9)
        point.time_from_start.sec, point.time_from_start.nanosec = divmod(nanoseconds, 1000000000)
        self.joint_pub.publish(JointTrajectory(joint_names=list(JOINT_NAMES), points=[point]))
        targets = ' '.join(f'{name}={value:.3f}' for name, value in zip(JOINT_NAMES, positions))
        self.get_logger().info(f'FK sent: {targets} (joint1: m; joint2–5: rad)')

    def destroy_node(self):
        with self._lock:
            self._running = False
        self._kb_thread.join(timeout=0.3)
        self.tf_listener.unregister()
        super().destroy_node()


def run_keyboard_control(args=None, gripper_factory=None):
    rclpy.init(args=args)
    node = None
    try:
        node = KeyboardArmController(gripper_factory=gripper_factory)
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


def main(args=None):
    run_keyboard_control(args=args)


if __name__ == '__main__':
    main()
