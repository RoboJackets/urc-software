"""Keep simulated command bounds consistent with the physical joint declarations."""

import math
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

import xacro


PACKAGE = Path(__file__).resolve().parents[1]


def expand_model(model, scale):
    source = (PACKAGE / 'urdf' / model).read_text()
    source = source.replace('$(find cartesian_controller_simulation)', str(PACKAGE))
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / model
        path.write_text(source)
        document = xacro.process_file(str(path), mappings={'arm_scale': str(scale)})
        return ET.fromstring(document.toxml())


class JointLimitChecks(unittest.TestCase):
    def check_interfaces(self, robot):
        for index in range(1, 6):
            name = f'joint{index}'
            limit = robot.find(f"joint[@name='{name}']/limit")
            control = robot.find(f"ros2_control/joint[@name='{name}']")
            for bound, field in (('min', 'lower'), ('max', 'upper')):
                value = control.find(
                    f"command_interface[@name='position']/param[@name='{bound}']").text
                self.assertAlmostEqual(float(value), float(limit.get(field)), msg=name)
            velocity = float(limit.get('velocity'))
            for bound, expected in (('min', -velocity), ('max', velocity)):
                value = control.find(
                    f"command_interface[@name='velocity']/param[@name='{bound}']").text
                self.assertAlmostEqual(float(value), expected, msg=name)

    def test_cad_model_matches_at_each_scale_without_changing_physical_limits(self):
        for scale in (0.25, 0.5, 1.0):
            with self.subTest(scale=scale):
                robot = expand_model('arm_updated.urdf.xacro', scale)
                self.check_interfaces(robot)
                expected = (
                    (0, 0.5 * scale, scale, 100),
                    (-2 * math.pi, 2 * math.pi, 10, 30),
                    (-math.pi, math.pi, 10, 30),
                    (-1.57, 1.57, 10, 8),
                    (-2 * math.pi, 2 * math.pi, 2, 8),
                )
                for index, values in enumerate(expected, start=1):
                    limit = robot.find(f"joint[@name='joint{index}']/limit")
                    for field, value in zip(('lower', 'upper', 'velocity', 'effort'), values):
                        self.assertAlmostEqual(float(limit.get(field)), value)

    def test_contact_topics_match_fortress_contact_system_and_ros_bridge(self):
        robot = expand_model('arm_updated.urdf.xacro', 0.5)
        for side in ('left', 'right'):
            sensor = robot.find(f"gazebo[@reference='{side}_finger']/sensor")
            expected = f'/gripper/{side}_contact'
            self.assertEqual(sensor.find('topic').text, expected)
            self.assertEqual(sensor.find('contact/topic').text, expected)

    def test_older_geometry_model_keeps_its_own_ranges(self):
        robot = expand_model('arm_gazebo.urdf.xacro', 1.0)
        self.check_interfaces(robot)
        slide = robot.find("joint[@name='joint1']/limit")
        wrist = robot.find("joint[@name='joint4']/limit")
        self.assertEqual(float(slide.get('lower')), -0.5)
        self.assertEqual(float(slide.get('upper')), 0.5)
        self.assertAlmostEqual(float(wrist.get('upper')), 2 * math.pi)


if __name__ == '__main__':
    unittest.main()
