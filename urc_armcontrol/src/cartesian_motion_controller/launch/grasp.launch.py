"""Start grasp coordination alongside the simulator and interactive keyboard client."""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    config = PathJoinSubstitution([
        FindPackageShare('cartesian_motion_controller'), 'config', 'grasp_coordinator.yaml'])
    return LaunchDescription([
        DeclareLaunchArgument('use_sim_time', default_value='true'),
        DeclareLaunchArgument('fixed_frame', default_value='world'),
        Node(
            package='cartesian_motion_controller', executable='grasp_coordinator.py',
            output='screen', parameters=[config, {
                'use_sim_time': ParameterValue(
                    LaunchConfiguration('use_sim_time'), value_type=bool),
                'fixed_frame': LaunchConfiguration('fixed_frame'),
            }]),
    ])
