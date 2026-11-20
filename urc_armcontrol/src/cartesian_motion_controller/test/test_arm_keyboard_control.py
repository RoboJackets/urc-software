"""Regressions for the bug fixes applied to the legacy keyboard node."""

from concurrent.futures import Future
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from builtin_interfaces.msg import Time as TimeMessage  # noqa: E402
from geometry_msgs.msg import TransformStamped  # noqa: E402
from keyboard_arm_control import (  # noqa: E402
    HOME_ORIENTATION, HOME_POSITION, JOINT_NAMES, KeyboardArmController,
    MODE_CARTESIAN, MODE_JOINT, TerminalKeyReader, parse_point_target,
)
from sensor_msgs.msg import JointState  # noqa: E402
from std_msgs.msg import String  # noqa: E402
from tf2_ros import TransformException  # noqa: E402


DESCRIPTION = '<robot>' + ''.join(
    f'<joint name="{name}"><limit lower="-1" upper="1"/></joint>'
    for name in JOINT_NAMES) + '</robot>'


class ControllerFixture(KeyboardArmController):
    def __init__(self, mode=MODE_CARTESIAN):
        self.test_parameters = {}
        self._declare_parameters()
        self._lock = threading.Lock()
        self._running = True
        self.position, self.orientation = HOME_POSITION.copy(), HOME_ORIENTATION
        self._current_joint_values, self._joint_received_at, self._joint_limits = {}, {}, {}
        self._joint_stamp = None
        self._target_joint_values = dict.fromkeys(JOINT_NAMES, 0.0)
        self._target_seeded = self._joint_command_pending = False
        self._controller_mode, self._mode_before_switch = mode, None
        self._switch_pending = self._switch_in_progress = False
        self._next_discovery_at = 0
        self._initialize_point_input()
        self._key_reader = TerminalKeyReader()
        self.cartesian_pub, self.joint_pub = Mock(), Mock()
        self.grasp_point_pub = Mock()
        self.switch_client, self.list_client = Mock(), Mock()
        self.gripper, self.logger = None, Mock()
        self.grasp_control = SimpleNamespace(owned=False, poll=lambda: False)
        transform = TransformStamped()
        transform.header.stamp.sec = 10
        transform.transform.translation.z = 0.3
        transform.transform.rotation.w = 1.0
        self.tf_buffer = Mock()
        self.tf_buffer.lookup_transform.return_value = transform
        self._description_callback(String(data=DESCRIPTION))
        self.receive_feedback([0.1] * 5)

    def declare_parameter(self, name, default):
        return SimpleNamespace(value=self.test_parameters.get(name, default))

    def get_logger(self):
        return self.logger

    def get_clock(self):
        return SimpleNamespace(now=lambda: SimpleNamespace(to_msg=lambda: TimeMessage(sec=10)))

    def receive_feedback(self, values, names=JOINT_NAMES):
        message = JointState(name=names, position=[float(value) for value in values])
        message.header.stamp.sec = 10
        self._joint_state_callback(message)

    def discover(self, names):
        future = Future()
        self.list_client.call_async.return_value = future
        self._next_discovery_at = 0
        self._discover_controller()
        future.set_result(SimpleNamespace(controller=[
            SimpleNamespace(name=name, state='active') for name in names]))


class KeyboardChecks(unittest.TestCase):
    def test_idle_ik_retains_command_despite_feedback_drift(self):
        node = ControllerFixture()
        node._publish()
        self.assertTrue(node._handle_arm_key('w'))
        node._publish()
        node.receive_feedback([0.8] * 5)
        for _ in range(5):
            node._publish()
        self.assertEqual(node.cartesian_pub.publish.call_args.args[0].pose.position.x, 0.005)

    def test_fk_publishes_once_and_ends_at_zero_velocity(self):
        node = ControllerFixture(MODE_JOINT)
        node._publish()
        for _ in range(5):
            node._publish()
        self.assertEqual(node.joint_pub.publish.call_count, 1)
        point = node.joint_pub.publish.call_args.args[0].points[0]
        self.assertEqual(list(point.velocities), [0.0] * 5)
        self.assertEqual(point.time_from_start.nanosec, 200000000)
        node._handle_arm_key('a')
        node._publish()
        self.assertEqual(node.joint_pub.publish.call_count, 2)

    def test_rotation_before_translation_and_control_c(self):
        node = ControllerFixture()
        node._publish()
        with patch('keyboard_arm_control.get_key', side_effect=['t', '\x03']):
            node._poll_keyboard()
        self.assertAlmostEqual(node.orientation.as_euler('xyz')[1], 0.03)
        self.assertFalse(node._running)
        with patch('keyboard_arm_control.rclpy.try_shutdown') as shutdown:
            node._publish()
            shutdown.assert_called_once()

    def test_both_rotation_pairs_cancel(self):
        node = ControllerFixture()
        node._publish()
        for key in 'tgfh':
            self.assertTrue(node._handle_arm_key(key))
        np.testing.assert_allclose(node.orientation.as_quat(), [0, 0, 0, 1], atol=1e-12)

    def test_eof_and_terminal_errors_stop_input(self):
        for outcome in ('', OSError('terminal disconnected')):
            node = ControllerFixture()
            with patch('keyboard_arm_control.get_key', side_effect=[outcome]):
                node._poll_keyboard()
            self.assertFalse(node._running)

    def test_startup_ignores_keys_and_uses_measured_pose(self):
        node = ControllerFixture()
        node.tf_buffer.lookup_transform.return_value.transform.translation.x = 0.2
        self.assertFalse(node._handle_arm_key('w'))
        node._publish()
        self.assertEqual(node.cartesian_pub.publish.call_args.args[0].pose.position.x, 0.2)
        node._publish()
        node.logger.info.assert_called_once_with(
            'Keyboard ready; holding the measured arm position.')

    def test_stale_feedback_stops_publishing_and_reseeds_on_recovery(self):
        node = ControllerFixture()
        node._publish()
        node._joint_received_at = dict.fromkeys(JOINT_NAMES, time.monotonic() - 2)
        for key in 'wrm':
            self.assertFalse(node._handle_arm_key(key))
        node._publish()
        self.assertEqual(node.cartesian_pub.publish.call_count, 1)
        self.assertFalse(node._switch_pending)
        self.assertFalse(node._target_seeded)
        node.receive_feedback([0.1] * 5)
        node.tf_buffer.lookup_transform.return_value.transform.translation.x = 0.2
        node._publish()
        self.assertEqual(node.cartesian_pub.publish.call_args.args[0].pose.position.x, 0.2)

    def test_missing_feedback_or_stale_transform_blocks_seeding(self):
        node = ControllerFixture()
        node._joint_received_at.pop('joint5')
        node._publish()
        node.cartesian_pub.publish.assert_not_called()
        self.assertIn('joint5', node.logger.warning.call_args.args[0])
        node.receive_feedback([0.1] * 5)
        node.tf_buffer.lookup_transform.return_value.header.stamp.sec = 1
        node._publish()
        self.assertIn('timestamps differ', node.logger.warning.call_args.args[0])

    def test_startup_reports_missing_limits_with_the_description_topic(self):
        node = ControllerFixture()
        node._joint_limits.clear()
        node._publish()
        warning = node.logger.warning.call_args.args[0]
        self.assertIn('Missing URDF limit for joint1', warning)
        self.assertIn('/robot_description', warning)
        node.cartesian_pub.publish.assert_not_called()

    def test_startup_reports_out_of_range_feedback_without_relaxing_limits(self):
        node = ControllerFixture()
        node._joint_limits['joint1'] = (0, 0.25)
        node.receive_feedback([-0.000001] + [0.1] * 4)
        node._publish()
        warning = node.logger.warning.call_args.args[0]
        self.assertIn('joint1 position -1e-06', warning)
        self.assertIn('[0, 0.25]', warning)
        node.cartesian_pub.publish.assert_not_called()

    def test_limit_roundoff_allows_commands_and_fk_seed_stays_within_bounds(self):
        for sign in (-1, 1):
            node = ControllerFixture(MODE_JOINT)
            node._joint_limits['joint3'] = (-np.pi, np.pi)
            node.receive_feedback([0.1, 0.1, sign * (np.pi + 1e-10), 0.1, 0.1])
            node._publish()
            positions = node.joint_pub.publish.call_args.args[0].points[0].positions
            self.assertEqual(positions[2], sign * np.pi)
            self.assertTrue(node._handle_arm_key('m'))

    def test_real_limit_violation_still_blocks_and_reports_overshoot(self):
        node = ControllerFixture()
        node._joint_limits['joint3'] = (-np.pi, np.pi)
        node.receive_feedback([0.1, 0.1, np.pi + 1e-6, 0.1, 0.1])
        node._publish()
        node.cartesian_pub.publish.assert_not_called()
        self.assertIn('excess=', node.logger.warning.call_args.args[0])
        self.assertFalse(node._handle_arm_key('m'))

    def test_startup_reports_unavailable_tf_with_frame_names(self):
        node = ControllerFixture()
        node.tf_buffer.lookup_transform.side_effect = TransformException('frame unavailable')
        node._publish()
        warning = node.logger.warning.call_args.args[0]
        self.assertIn('arm_base_link <- tool0', warning)
        self.assertIn('frame unavailable', warning)
        node.cartesian_pub.publish.assert_not_called()

    def test_invalid_feedback_is_ignored_and_out_of_range_blocks_keys(self):
        node = ControllerFixture()
        node._publish()
        node.receive_feedback([float('nan')] * 5)
        self.assertEqual(node._current_joint_values['joint1'], 0.1)
        node.receive_feedback([0], names=JOINT_NAMES)
        node.receive_feedback([2] * 5)
        self.assertFalse(node._handle_arm_key('w'))

    def test_joint_targets_clamp_to_urdf_and_ignore_feedback_drift(self):
        node = ControllerFixture(MODE_JOINT)
        node._publish()
        node.joint_step = 10
        node._handle_arm_key('w')
        self.assertEqual(node._target_joint_values['joint1'], 1)
        node.receive_feedback([0.2] * 5)
        node._publish()
        self.assertEqual(node.joint_pub.publish.call_args.args[0].points[0].positions[0], 1)

    def test_reset_is_explicit(self):
        node = ControllerFixture()
        node._publish()
        node._handle_arm_key('w')
        self.assertEqual(node.position[0], 0.005)
        node._handle_arm_key('r')
        np.testing.assert_allclose(node.position, HOME_POSITION)

    def test_gripper_input_does_not_require_arm_feedback(self):
        node = ControllerFixture()
        node._joint_received_at.clear()
        node.gripper = Mock()
        node.gripper.handle_key.return_value = True
        with patch('keyboard_arm_control.get_key', side_effect=['o', '\x03']):
            node._poll_keyboard()
        node.gripper.handle_key.assert_called_once_with('o')

    def test_switch_changes_mode_only_after_confirmation(self):
        node = ControllerFixture()
        node._publish()
        future = Future()
        node.switch_client.call_async.return_value = future
        node._handle_arm_key('m')
        node._publish()
        self.assertEqual(node._controller_mode, MODE_CARTESIAN)
        self.assertFalse(node._handle_arm_key('w'))
        request = node.switch_client.call_async.call_args.args[0]
        self.assertEqual(request.deactivate_controllers, [MODE_CARTESIAN])
        future.set_result(SimpleNamespace(ok=True))
        self.assertEqual(node._controller_mode, MODE_JOINT)
        self.assertFalse(node._target_seeded)
        node._publish()
        positions = node.joint_pub.publish.call_args.args[0].points[0].positions
        self.assertEqual(list(positions), [0.1] * 5)

    def test_failed_switch_retains_previous_target_after_rediscovery(self):
        node = ControllerFixture(MODE_JOINT)
        node._publish()
        node._handle_arm_key('w')
        target = node._target_joint_values['joint1']
        future = Future()
        node.switch_client.call_async.return_value = future
        node.switch_controller()
        future.set_result(SimpleNamespace(ok=False))
        self.assertIsNone(node._controller_mode)
        node.receive_feedback([0.3] * 5)
        node.discover([MODE_JOINT])
        node._publish()
        positions = node.joint_pub.publish.call_args.args[0].points[0].positions
        self.assertAlmostEqual(positions[0], target)

    def test_unknown_or_ambiguous_controller_blocks_commands(self):
        node = ControllerFixture(mode=None)
        node.discover([MODE_CARTESIAN, MODE_JOINT])
        self.assertIsNone(node._controller_mode)
        self.assertFalse(node._handle_arm_key('w'))
        node.discover([MODE_JOINT])
        node._publish()
        node.joint_pub.publish.assert_called_once()

    def test_unavailable_switch_service_keeps_existing_mode(self):
        node = ControllerFixture()
        node._publish()
        node.switch_client.service_is_ready.return_value = False
        node._handle_arm_key('m')
        node._publish()
        self.assertEqual(node._controller_mode, MODE_CARTESIAN)
        self.assertFalse(node._switch_in_progress)
        self.assertFalse(node._switch_pending)
        self.assertTrue(node._handle_arm_key('w'))

    def test_invalid_limits_do_not_replace_valid_limits(self):
        node = ControllerFixture()
        previous = dict(node._joint_limits)
        node._description_callback(String(data='<robot/>'))
        self.assertEqual(node._joint_limits, previous)

    def test_invalid_parameters_are_rejected(self):
        node = ControllerFixture()
        node.test_parameters['publish_rate_hz'] = 0.0
        with self.assertRaisesRegex(ValueError, 'publish_rate_hz'):
            node._declare_parameters()


class PointModeChecks(unittest.TestCase):
    def node(self):
        node = ControllerFixture()
        node._publish()
        self.assertTrue(node._handle_arm_key('p'))
        return node

    def type_target(self, node, text):
        self.assertTrue(node._handle_arm_key('\n'))
        for key in text + '\n':
            self.assertTrue(node._handle_point_input(key))

    def test_point_references_report_rover_and_tool_world_positions(self):
        node = self.node()
        node.logger.reset_mock()
        node.tf_buffer.lookup_transform.reset_mock()
        node._report_point_references()
        sources = [call.args[:2] for call in node.tf_buffer.lookup_transform.call_args_list]
        self.assertEqual(sources, [('world', node.rover_frame), ('world', node.tool_frame)])
        messages = [call.args[0] for call in node.logger.info.call_args_list]
        self.assertTrue(any('Rover world position [world]' in text for text in messages))
        self.assertTrue(any('Tool world position [world] (tool0 origin)' in text
                            and 'z=0.300 m' in text for text in messages))

    def test_unavailable_rover_does_not_hide_tool_reference(self):
        node = self.node()
        transform = node.tf_buffer.lookup_transform.return_value
        node.tf_buffer.lookup_transform.side_effect = [TransformException('missing'), transform]
        node.logger.reset_mock()
        node._report_point_references()
        self.assertIn('Rover reference unavailable', node.logger.warning.call_args.args[0])
        self.assertIn('Tool world position', node.logger.info.call_args.args[0])
        transform.header.stamp.sec = 8
        node.tf_buffer.lookup_transform.side_effect = [TransformException('missing'), transform]
        node.logger.reset_mock()
        node._report_point_references()
        node.logger.info.assert_not_called()
        self.assertIn('Tool reference unavailable', node.logger.warning.call_args.args[0])

    def reached_messages(self, node):
        return [call.args[0] for call in node.logger.info.call_args_list
                if call.args[0].startswith('Done! IK point reached')]

    def test_point_reports_arrival_from_measured_position_only_once(self):
        node = self.node()
        self.type_target(node, '0.2 0.0 0.3 arm_base_link')
        node._publish()
        self.assertEqual(self.reached_messages(node), [])
        node.tf_buffer.lookup_transform.return_value.transform.translation.x = 0.195
        node._publish()
        node._publish()
        self.assertEqual(len(self.reached_messages(node)), 1)
        self.assertIn('arm_base_link', self.reached_messages(node)[0])
        self.type_target(node, '0.195 0.0 0.3 arm_base_link')
        node._publish()
        self.assertEqual(len(self.reached_messages(node)), 2)

    def test_missing_stale_or_invalid_tool_feedback_cannot_confirm_arrival(self):
        node = self.node()
        self.type_target(node, '0.2 0.0 0.3 arm_base_link')
        node._publish()
        transform = node.tf_buffer.lookup_transform.return_value
        transform.transform.translation.x = 0.2
        node.tf_buffer.lookup_transform.side_effect = TransformException('missing')
        node._publish()
        node.tf_buffer.lookup_transform.side_effect = None
        transform.header.stamp.sec = 8
        node._publish()
        transform.header.stamp.sec = 10
        transform.transform.translation.x = float('nan')
        node._publish()
        self.assertEqual(self.reached_messages(node), [])
        transform.transform.translation.x = 0.2
        node._joint_received_at = dict.fromkeys(JOINT_NAMES, time.monotonic() - 2)
        node._publish()
        node.receive_feedback([0.1] * 5)
        node._publish()
        self.assertEqual(self.reached_messages(node), [])
        self.assertIsNone(node._point_goal)

    def test_new_point_replaces_arrival_target_and_jogging_cancels_it(self):
        node = self.node()
        self.type_target(node, '0.2 0.0 0.3 arm_base_link')
        node._publish()
        self.type_target(node, '0.4 0.0 0.3 arm_base_link')
        node._publish()
        node.tf_buffer.lookup_transform.return_value.transform.translation.x = 0.2
        node._publish()
        self.assertEqual(self.reached_messages(node), [])
        self.assertFalse(node._handle_arm_key('w'))
        self.assertIsNotNone(node._point_goal)
        node._handle_arm_key('p')
        node._handle_arm_key('w')
        self.assertIsNone(node._point_goal)

    def test_point_mode_blocks_jogging_and_preserves_orientation(self):
        node = self.node()
        orientation = node.orientation.as_quat().copy()
        self.assertFalse(node._handle_arm_key('w'))
        self.type_target(node, '0.15, -0.1, 0.4 arm_base_link')
        node._publish()
        np.testing.assert_allclose(node.position, [0.15, -0.1, 0.4])
        np.testing.assert_allclose(node.orientation.as_quat(), orientation)
        self.assertTrue(node._handle_arm_key('p'))
        self.assertTrue(node._handle_arm_key('w'))
        self.assertAlmostEqual(node.position[0], 0.155)

    def test_grasp_is_explicit_and_does_not_replace_manual_hold_target(self):
        node = self.node()
        before = node.position.copy()
        self.assertEqual(node.point_frame, 'world')
        self.type_target(node, 'grasp 0.3 0.2 0.1')
        node._publish()
        message = node.grasp_point_pub.publish.call_args.args[0]
        self.assertEqual(message.header.frame_id, 'world')
        self.assertEqual(message.point.x, 0.3)
        np.testing.assert_allclose(node.position, before)

    def test_missing_coordinator_rejects_grasp(self):
        node = self.node()
        node.grasp_point_pub.get_subscription_count.return_value = 0
        self.type_target(node, 'grasp 0.3 0.2 0.1')
        node._publish()
        node.grasp_point_pub.publish.assert_not_called()
        self.assertIn('grasp.launch.py', node.logger.warning.call_args.args[0])

    def test_invalid_or_oversized_input_keeps_previous_target(self):
        for text in ('nan 0 0', '1 2', 'grasp inf 0 0', '0 0 ' + '1' * 170):
            node = self.node()
            before = node.position.copy()
            self.type_target(node, text)
            node._publish()
            np.testing.assert_allclose(node.position, before)
            node.grasp_point_pub.publish.assert_not_called()

    def test_escape_and_backspace_are_editing_commands(self):
        node = self.node()
        self.type_target(node, '0.1 0.0 0.29\x7f arm_base_link')
        node._publish()
        self.assertAlmostEqual(node.position[2], 0.2)
        node._handle_arm_key('\n')
        node._handle_point_input('9')
        node._handle_point_input('\x1b')
        self.assertIsNone(node._point_text)
        self.assertIsNone(node._point_request)

    def test_stale_feedback_and_mode_changes_discard_queued_points(self):
        node = self.node()
        before = node.position.copy()
        self.type_target(node, '0.4 0.3 0.2')
        node._joint_received_at = dict.fromkeys(JOINT_NAMES, time.monotonic() - 2)
        node._publish()
        np.testing.assert_allclose(node.position, before)
        node.receive_feedback([0.1] * 5)
        node._publish()  # Fresh feedback must re-seed before accepting another target.
        self.type_target(node, '0.4 0.3 0.2')
        node._handle_arm_key('m')
        self.assertIsNone(node._point_request)

    def test_point_distance_does_not_restrict_exact_targets(self):
        node = self.node()
        self.type_target(node, '0.8 0.0 0.3 arm_base_link')
        node._publish()
        np.testing.assert_allclose(node.position, [0.8, 0.0, 0.3])
        message = node.cartesian_pub.publish.call_args.args[0]
        self.assertAlmostEqual(message.pose.position.x, 0.8)
        self.assertFalse(any('max_cartesian_jump_m' in str(call)
                             for call in node.logger.warning.call_args_list))

    def test_home_rejects_large_translation_rotation_and_joint_jumps(self):
        node = self.node()
        transform = node.tf_buffer.lookup_transform.return_value
        node._ik_input_mode = 'jog'
        transform.transform.translation.x = 2.0
        self.assertFalse(node._reset_home())
        transform.transform.translation.x = 0.0
        transform.transform.rotation.z = np.sin(0.5)
        transform.transform.rotation.w = np.cos(0.5)
        self.assertFalse(node._reset_home())  # Home orientation exceeds the configured cap.
        node.max_home_rotation = 4.0
        self.assertTrue(node._reset_home())
        node._controller_mode = MODE_JOINT
        self.assertFalse(node._reset_home())  # Prismatic joint exceeds its 0.025 m cap.
        node.receive_feedback([0.01] * 5)
        self.assertTrue(node._reset_home())

    def test_static_frame_transform_is_applied(self):
        node = self.node()
        transform = node.tf_buffer.lookup_transform.return_value
        transform.header.stamp.sec = 0
        transform.transform.translation.x = 1.0
        transform.transform.translation.z = 0.0
        self.assertEqual(node.point_frame, 'world')
        self.type_target(node, '0.2 0.3 0.4')
        node._publish()
        np.testing.assert_allclose(node.position, [1.2, 0.3, 0.4])

    def test_missing_transform_keeps_previous_target(self):
        node = self.node()
        before = node.position.copy()
        node.tf_buffer.lookup_transform.side_effect = TransformException('missing frame')
        self.type_target(node, '0.2 0.3 0.4 unknown')
        node._publish()
        np.testing.assert_allclose(node.position, before)

    def test_frame_names_preserve_case_and_coordinates_are_absolute(self):
        self.assertEqual(parse_point_target('1 -2 3 MyFrame', 'base'),
                         ((1., -2., 3.), 'MyFrame', False))

    def test_point_entry_requires_ik_and_excludes_grasp_ownership(self):
        node = self.node()
        node.grasp_control.owned = True
        self.assertFalse(node._handle_arm_key('\n'))
        self.assertFalse(node._handle_arm_key('p'))
        node.grasp_control.owned = False
        node._controller_mode = MODE_JOINT
        self.assertFalse(node._handle_arm_key('p'))


if __name__ == '__main__':
    unittest.main()
