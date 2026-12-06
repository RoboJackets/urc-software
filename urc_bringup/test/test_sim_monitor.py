"""Checks for clock discontinuities, stream rates and observed arm response."""

import csv
import json
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from sim_monitor_metrics import (  # noqa: E402
    GoalResponse, SimulationClock, StreamRate, joint_errors, pose_error, pose_values,
)
from sim_monitor_report import MonitorReport  # noqa: E402
from sim_monitor_system import gazebo_command, process_ticks  # noqa: E402


class RateChecks(unittest.TestCase):
    def test_wall_and_sim_rates_are_distinct(self):
        rate = StreamRate()
        for index in range(10):
            rate.receive(index * 0.1, size=1000)
        row = rate.sample('camera', 1.0, 1.0, 0.5)
        self.assertEqual(row['camera_wall_hz'], 10)
        self.assertEqual(row['camera_sim_hz'], 20)
        self.assertEqual(row['camera_mb_s'], 0.01)
        self.assertAlmostEqual(row['camera_max_gap_ms'], 100)
        row = rate.sample('camera', 2.0, 1.0, 0.5)
        self.assertEqual(row['camera_wall_hz'], 0)
        self.assertAlmostEqual(row['camera_age_s'], 1.1)

    def test_unobserved_stream_is_unavailable(self):
        row = StreamRate().sample('camera', 1, 1, None)
        self.assertTrue(all(value is None for value in row.values()))

    def test_paused_sim_has_no_sim_rate(self):
        rate = StreamRate()
        rate.receive(0)
        self.assertIsNone(rate.sample('joints', 1, 1, 0)['joints_sim_hz'])


class ClockChecks(unittest.TestCase):
    def test_slow_simulation(self):
        clock = SimulationClock()
        clock.receive(10, 0)
        clock.sample(0, 1, 3)
        clock.receive(10.25, 1)
        row, delta = clock.sample(1, 1, 3)
        self.assertEqual(row['rtf_from_clock'], 0.25)
        self.assertEqual(delta, 0.25)

    def test_clock_reset_invalidates_window(self):
        clock = SimulationClock()
        clock.receive(10, 0)
        clock.sample(0, 1, 3)
        clock.receive(0, 0.5)
        clock.receive(11, 1)
        row, delta = clock.sample(1, 1, 3)
        self.assertEqual(row['clock_state'], 'clock_reset')
        self.assertIsNone(delta)
        clock.receive(11.5, 2)
        self.assertEqual(clock.sample(2, 1, 3)[0]['rtf_from_clock'], 0.5)

    def test_missing_and_stale_clock(self):
        clock = SimulationClock()
        self.assertEqual(clock.sample(0, 1, 3)[0]['clock_state'], 'waiting')
        clock.receive(0, 0)
        row, delta = clock.sample(4, 1, 3)
        self.assertEqual(row['clock_state'], 'clock_idle')
        self.assertIsNone(delta)


class ArmResponseChecks(unittest.TestCase):
    def test_repeated_targets_do_not_restart_settling(self):
        response = GoalResponse(0.2, 1)
        response.command((1, 2), 0)
        response.feedback((0, 0), True, 0.1)
        response.command((1, 2), 0.2)
        response.feedback((0, 0), True, 0.4)
        self.assertEqual(response.settle_wall_s, 0.4)
        self.assertEqual(response.completed, 1)
        response.feedback((0, 0), True, 0.5)
        self.assertEqual(response.completed, 1)
        response.command((2, 2), 0.6)
        self.assertIsNone(response.settle_wall_s)
        self.assertIsNone(response.sample('ik', 0.6, ('x', 'y'))['ik_x'])

    def test_dwell_requires_fresh_continuous_feedback(self):
        response = GoalResponse(0.2, 1)
        response.command((1,), 0)
        response.feedback((0,), True, 0.1)
        response.feedback((0,), True, 2)
        self.assertIsNone(response.settle_wall_s)
        response.feedback((1,), False, 2.1)
        response.feedback((0,), True, 2.2)
        response.feedback((0,), True, 2.5)
        self.assertEqual(response.settle_wall_s, 2.5)
        self.assertIsNone(response.sample('fk', 4, ('error',))['fk_error'])

    def test_joint_errors_keep_units_separate(self):
        goal = (('joint1', 0.1), ('joint2', 0.5))
        errors = joint_errors(goal, {'joint1': 0.09, 'joint2': 0.4}, {'joint1'})
        self.assertAlmostEqual(errors[0], 0.01)
        self.assertAlmostEqual(errors[1], 0.1)
        self.assertIsNone(joint_errors(goal, {'joint1': 0.1}, {'joint1'}))

    def test_pose_error_ignores_quaternion_sign(self):
        self.assertEqual(pose_error((0, 0, 0, 0, 0, 0, 1),
                                    (0, 0, 0, 0, 0, 0, -1)), (0, 0))
        position = SimpleNamespace(x=0, y=0, z=0)
        rotation = SimpleNamespace(x=0, y=0, z=0, w=0)
        pose = SimpleNamespace(position=position, orientation=rotation)
        self.assertIsNone(pose_values(pose))
        rotation.w = 2
        self.assertEqual(pose_values(pose)[-1], 1)
        position.x = math.nan
        self.assertIsNone(pose_values(pose))


class OutputChecks(unittest.TestCase):
    def test_report_retains_missing_values_and_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            report = MonitorReport(directory, '../baseline', {})
            report.write(dict(window_wall_s=1, rtf_from_clock=None, camera_wall_hz=None))
            report.write(dict(window_wall_s=2, rtf_from_clock=0.5, camera_wall_hz=15))
            report.close()
            self.assertEqual(report.path.parent, Path(directory))
            with report.path.open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[0]['rtf_from_clock'], '')
            summary = json.loads(report.path.with_suffix('.json').read_text())
            self.assertEqual(summary['samples'], 2)
            self.assertEqual(summary['metrics']['rtf_from_clock']['mean'], 0.5)

    def test_process_names_and_cpu_fields(self):
        self.assertTrue(gazebo_command(['ruby', '/usr/bin/ign', 'gazebo', '-r']))
        self.assertTrue(gazebo_command(['/usr/libexec/gz-sim-server']))
        self.assertFalse(gazebo_command(['python3', 'sim_monitor.py']))
        fields = ['S'] + ['0'] * 19
        fields[11], fields[12], fields[19] = '15', '5', '1234'
        self.assertEqual(process_ticks('12 (name with ) parens) ' + ' '.join(fields)),
                         (20, 1234))


if __name__ == '__main__':
    unittest.main()
