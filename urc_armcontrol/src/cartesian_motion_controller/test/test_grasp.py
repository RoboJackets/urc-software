"""Grasp reachability, contact outcomes and command ownership regressions."""

from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from arm_reachability import ArmKinematics, plan_grasp  # noqa: E402
from grasp_coordinator import GraspCoordinator, GraspInterfaces, GraspSequence  # noqa: E402
from keyboard_arm_control import KeyboardGraspControl  # noqa: E402
from std_srvs.srv import SetBool  # noqa: E402


PACKAGE = Path(__file__).resolve().parents[1]
SETTINGS = yaml.safe_load((PACKAGE / 'config/grasp_coordinator.yaml').read_text())[
    'grasp_coordinator']['ros__parameters']
DESCRIPTION = '''<robot name="test">
<joint name="slide" type="prismatic">
  <parent link="base"/><child link="tool"/><axis xyz="1 0 0"/>
  <limit lower="0" upper="1" velocity="0.1"/>
</joint>
<joint name="finger" type="prismatic">
  <parent link="tool"/><child link="finger"/><axis xyz="0 1 0"/>
  <limit lower="0" upper="0.04" velocity="0.02"/>
</joint></robot>'''


class ReadinessChecks(unittest.TestCase):
    def feedback(self):
        io = object.__new__(GraspInterfaces)
        io.model = SimpleNamespace(
            joints=[SimpleNamespace(name='slide', lower=0., upper=1.)],
            finger=SimpleNamespace(lower=0., upper=0.04))
        io.require_contact_feedback = True
        io.settings = {'feedback_timeout_s': 1.0}
        io.joints = {'slide': 0.1}
        io.joint_times = {'slide': time.monotonic()}
        io.joint_stamp = SimpleNamespace()
        io.fresh_stamp = Mock(return_value=True)
        io._telemetry(SimpleNamespace(
            opening_width_m=0.04, opening_speed_mps=0., left_force_n=0., right_force_n=0.,
            header=SimpleNamespace(stamp=SimpleNamespace())))
        return io

    def test_fresh_zero_contact_force_is_ready(self):
        io = self.feedback()
        self.assertTrue(io.ready())
        self.assertIsNone(io.readiness_problem())

    def test_invalid_contact_feedback_is_identified(self):
        io = self.feedback()
        message = io.telemetry
        message.left_force_n = float('nan')
        io._telemetry(message)
        self.assertFalse(io.ready())
        self.assertIn('left_force=nan', io.readiness_problem())
        self.assertIn('contact feedback', io.readiness_problem())

    def test_contact_bypass_accepts_missing_forces_but_not_invalid_motion(self):
        io = self.feedback()
        io.require_contact_feedback = False
        message = io.telemetry
        message.left_force_n = message.right_force_n = float('nan')
        io._telemetry(message)
        self.assertTrue(io.ready())
        self.assertTrue(np.isnan(io.telemetry.left_force_n))
        message.opening_width_m = float('nan')
        io._telemetry(message)
        self.assertFalse(io.ready())

    def test_stale_feedback_and_joint_limits_are_identified(self):
        io = self.feedback()
        io.telemetry_time -= 2.0
        self.assertIn('telemetry reception is stale', io.readiness_problem())
        io.telemetry_time = time.monotonic()
        io.fresh_stamp.return_value = False
        self.assertIn('check use_sim_time', io.readiness_problem())
        io.fresh_stamp.return_value = True
        io.joints['slide'] = 2.0
        self.assertIn('slide feedback is outside URDF limits', io.readiness_problem())

    def test_request_reports_feedback_and_controller_failures(self):
        io = self.feedback()
        io.telemetry_time -= 2.0
        io.report = Mock()
        coordinator = SimpleNamespace(
            planning=None, sequence=None, owned=False, ownership_future=None, io=io,
            controllers_ok=False, controller_problem='controllers not active: gripper_controller',
            _controllers_ready=Mock(return_value=False))
        GraspCoordinator._request(coordinator, None)
        message = io.report.call_args.args[0]
        self.assertIn('telemetry reception is stale', message)
        self.assertIn('controllers not active: gripper_controller', message)


class ReachabilityChecks(unittest.TestCase):
    def setUp(self):
        self.model = ArmKinematics(DESCRIPTION, 'base', 'tool', 'finger')
        self.settings = dict(SETTINGS, planning_timeout_s=5.0)
        self.cancelled = threading.Event()

    def plan(self, x, z=0.0):
        target = np.eye(4)
        target[:3, 3] = [x, 0, z]
        return plan_grasp(self.model, [0.5], [target], np.eye(4),
                          self.settings, self.cancelled)

    def test_reachable_pose_needs_no_rover_motion(self):
        self.assertIsNone(self.plan(0.7))

    def test_rover_displacement_sign_and_zero_height(self):
        displacement = self.plan(1.2)
        np.testing.assert_allclose(displacement, [0.2, 0, 0], atol=1e-6)

    def test_planar_search_cannot_fix_height(self):
        with self.assertRaisesRegex(ValueError, 'height'):
            self.plan(0.5, z=0.2)

    def test_cancellation_interrupts_search(self):
        self.cancelled.set()
        with self.assertRaises(TimeoutError):
            self.plan(0.5)

    def test_invalid_limits_are_rejected(self):
        with self.assertRaises(ValueError):
            ArmKinematics(DESCRIPTION.replace('upper="1"', 'upper="0"'),
                          'base', 'tool', 'finger')


class SequenceChecks(unittest.TestCase):
    def setUp(self):
        self.target = np.eye(4)
        self.sequence = GraspSequence([self.target], SETTINGS, 0.0)
        self.telemetry = SimpleNamespace(opening_width_m=0.07, left_force_n=0.0,
                                         right_force_n=0.0)

    def step(self, now):
        return self.sequence.advance(now, self.target, self.telemetry, 0.0)

    def close(self):
        self.step(0.0)
        self.step(0.1)
        self.step(0.7)
        self.assertEqual(self.sequence.stage, 'closing')

    def test_closure_waits_for_arm_settling(self):
        self.step(0.0)
        self.step(0.1)
        self.assertEqual(self.sequence.stage, 'approaching')
        self.step(0.7)
        self.assertEqual(self.sequence.stage, 'closing')

    def test_missing_contact_allows_closing_but_never_reports_success(self):
        self.telemetry.left_force_n = self.telemetry.right_force_n = float('nan')
        self.close()
        _, width, result = self.step(0.8)
        self.assertLess(width, self.telemetry.opening_width_m)
        self.assertIsNone(result)
        self.telemetry.opening_width_m = 0.0
        self.assertEqual(self.step(0.9)[2],
                         'failed: gripper closed; contact feedback unavailable')

    def test_bilateral_contact_is_held_before_success(self):
        self.close()
        self.telemetry.left_force_n = self.telemetry.right_force_n = 2.0
        self.assertIsNone(self.step(0.8)[2])
        self.assertEqual(self.step(1.2)[2], 'succeeded: bilateral contact')

    def test_empty_closure_and_one_sided_contact_fail(self):
        self.close()
        self.telemetry.opening_width_m = 0.0
        self.assertIn('without an object', self.step(0.8)[2])
        self.telemetry.opening_width_m = 0.02
        self.telemetry.left_force_n = 2.0
        self.step(0.9)
        self.assertIn('one-sided', self.step(1.3)[2])

    def test_arm_drift_aborts_closure(self):
        self.close()
        actual = self.target.copy()
        actual[0, 3] = 0.02
        result = self.sequence.advance(0.8, actual, self.telemetry, 0.0)[2]
        self.assertIn('moved away', result)


class OwnershipChecks(unittest.TestCase):
    def setUp(self):
        self.node = Mock()
        self.node._lock = threading.Lock()
        self.node._running = self.node._target_seeded = True
        self.node._switch_pending = self.node._switch_in_progress = False
        self.node._controller_mode = 'cartesian_motion_controller'
        self.node._positive_parameter.return_value = 3.0
        self.node.declare_parameter.side_effect = lambda name, value: SimpleNamespace(value=value)
        self.node._feedback_ready_locked.return_value = True
        self.control = KeyboardGraspControl(self.node)

    def request(self, acquire):
        return self.control._request(SetBool.Request(data=acquire), SetBool.Response())

    def test_acquire_blocks_manual_gripper_and_release_reseeds(self):
        self.assertTrue(self.request(True).success)
        self.assertFalse(self.control.manual_gripper_allowed())
        self.assertTrue(self.request(False).success)
        self.assertFalse(self.node._target_seeded)

    def test_fk_rejects_grasp_but_allows_manual_gripper(self):
        self.node._controller_mode = 'joint_trajectory_controller'
        self.assertFalse(self.request(True).success)
        self.assertTrue(self.control.manual_gripper_allowed())

    def test_expired_lease_releases_and_reseeds(self):
        self.request(True)
        self.control.deadline = time.monotonic() - 1
        self.assertFalse(self.control.poll())
        self.assertFalse(self.node._target_seeded)

    def test_mode_switch_requests_cancellation_before_releasing(self):
        self.request(True)
        self.node._switch_pending = True
        self.assertTrue(self.control.poll())
        self.control.cancel.call_async.assert_called_once()
        self.assertTrue(self.control.owned)
