import os
from launch import LaunchDescription
from launch.actions import (
    AppendEnvironmentVariable,
    DeclareLaunchArgument,
    IncludeLaunchDescription,
    RegisterEventHandler,
    TimerAction,
    EmitEvent,
    LogInfo,
)
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.conditions import IfCondition
from launch.substitutions import (
    LaunchConfiguration,
    Command,
    PathJoinSubstitution,
    PythonExpression,
)
from launch_ros.descriptions import ParameterValue
from ament_index_python.packages import get_package_share_directory
from launch_ros.actions import Node


def generate_launch_description():
    path_ros_gazebo_sim = get_package_share_directory("ros_gz_sim")
    path_urc_hw_description = get_package_share_directory("urc_hw_description")
    path_urc_bringup = get_package_share_directory("urc_bringup")
    path_arm = get_package_share_directory("cartesian_controller_simulation")

    controller_config_file_dir = os.path.join(
        path_urc_bringup, "config", "test_controllers.yaml"
    )

    set_arm_resource_path = AppendEnvironmentVariable(
        "IGN_GAZEBO_RESOURCE_PATH",
        os.path.dirname(path_arm),
    )

    sim_world_arg = DeclareLaunchArgument(
        "world",
        default_value="marsyard2020.sdf",
        description="Name of the world file (not full path)",
    )

    walli_xacro = DeclareLaunchArgument(
        "walli_xacro",
        default_value=os.path.join(
            path_urc_hw_description,
            "urdf/simplified_swerve",
            # "simplified_swerve_arm.urdf.xacro",
            "simplified_swerve_arm_and_cam.urdf.xacro",
        ),
        description="Path to xacro file",
    )

    arm_scale_arg = DeclareLaunchArgument(
        "arm_scale",
        default_value="0.5",
        description="Uniform arm size relative to CAD (1.0 is original size)",
    )

    bridge_yaml = DeclareLaunchArgument(
        "bridge_yaml",
        default_value=os.path.join(path_urc_bringup, "config", "sim_config.yaml"),
        description="bridge YAML config",
    )

    spawn_rocker_effort = DeclareLaunchArgument(
        "spawn_rocker_effort_controller",
        default_value="true",
        description="Enable the rocker effort controller and pitch PID loop",
    )

    autonomy_arg = DeclareLaunchArgument(
        "autonomy",
        default_value="false",
        description="Launch autonomy nodes",
    )

    add_cube_arg = DeclareLaunchArgument(
        "add_cube",
        default_value="false",
        description="Spawn a large cube obstacle in front of the rover",
    )

    cube_x_arg = DeclareLaunchArgument(
        "cube_x",
        default_value="8.0",
        description="X position for front cube obstacle (used when add_cube is true)",
    )

    cube_y_arg = DeclareLaunchArgument(
        "cube_y",
        default_value="0.0",
        description="Y position for front cube obstacle (used when add_cube is true)",
    )

    add_incline_arg = DeclareLaunchArgument(
        "add_incline",
        default_value="false",
        description="Spawn an inclined plane obstacle",
    )

    incline_x_arg = DeclareLaunchArgument(
        "incline_x",
        default_value="2.0",
        description="X position for incline obstacle (used when add_incline is true)",
    )

    incline_y_arg = DeclareLaunchArgument(
        "incline_y",
        default_value="0.0",
        description="Y position for incline obstacle (used when add_incline is true)",
    )

    incline_slope_arg = DeclareLaunchArgument(
        "incline_slope",
        default_value="15.0",
        description="Incline slope in degrees (used when add_incline is true)",
    )

    gripper_gui_arg = DeclareLaunchArgument(
        "gripper_gui",
        default_value="false",
        description="Open rqt trajectory sliders; select gripper_controller to move the claw",
    )

    gui_config_arg = DeclareLaunchArgument(
        "gui_config",
        default_value=os.path.join(path_urc_bringup, "config", "sim_gui.config"),
        description="Gazebo GUI layout with an expandable arm camera panel",
    )

    monitor_arg = DeclareLaunchArgument(
        "monitor", default_value="false",
        description="Log simulation speed, stream rates, arm tracking and CPU usage",
    )
    monitor_label_arg = DeclareLaunchArgument(
        "monitor_label", default_value="sim",
        description="Experiment label for performance CSV and summary files",
    )
    performance_monitor = Node(
        package="urc_bringup",
        executable="sim_monitor.py",
        arguments=[
            "--label", LaunchConfiguration("monitor_label"),
            "--world", LaunchConfiguration("world"),
        ],
        parameters=[os.path.join(path_urc_bringup, "config", "sim_monitor.yaml")],
        condition=IfCondition(LaunchConfiguration("monitor")),
        output="screen",
    )

    gripper_gui = Node(
        package="rqt_gui",
        executable="rqt_gui",
        arguments=["--standalone", "rqt_joint_trajectory_controller"],
        parameters=[{"use_sim_time": True}],
        condition=IfCondition(LaunchConfiguration("gripper_gui")),
        output="screen",
    )

    gripper_telemetry = Node(
        package="cartesian_controller_simulation",
        executable="gripper_telemetry.py",
        parameters=[{"use_sim_time": True}],
        output="screen",
    )

    world_filename = LaunchConfiguration("world")
    walli_xacro_config = LaunchConfiguration("walli_xacro")
    cube_x = LaunchConfiguration("cube_x")
    cube_y = LaunchConfiguration("cube_y")
    incline_x = LaunchConfiguration("incline_x")
    incline_y = LaunchConfiguration("incline_y")
    incline_slope = LaunchConfiguration("incline_slope")
    cube_sdf_path = os.path.join(
        path_urc_hw_description, "world", "obstacles", "large_cube.sdf"
    )
    incline_sdf_path = os.path.join(
        path_urc_hw_description, "world", "obstacles", "incline_plane.sdf"
    )
    incline_pitch_rad = PythonExpression(
        ["-float(", incline_slope, ") * 3.141592653589793 / 180.0"]
    )

    world_path = PathJoinSubstitution([path_urc_hw_description, "world", world_filename])

    robot_urdf_file = ParameterValue(
        Command(
            [
                "xacro ",
                walli_xacro_config,
                " use_sim:=",
                "true",
                " arm_scale:=",
                LaunchConfiguration("arm_scale"),
            ]
        ),
        value_type=str,
    )

    # Start Gazebo and immediately run the simulation (-r)
    gz_sim = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(path_ros_gazebo_sim, "launch", "gz_sim.launch.py")
        ),
        launch_arguments={
            "gz_args": [
                "-r ", world_path,
                " --gui-config ", LaunchConfiguration("gui_config"),
            ],
        }.items(),
    )

    bridge = Node(
        package="ros_gz_bridge",
        executable="parameter_bridge",
        name="ros_gz_bridge",
        output="screen",
        parameters=[{"config_file": LaunchConfiguration("bridge_yaml")}],
    )

    arm_camera = Node(
        package="ros_gz_bridge",
        executable="parameter_bridge",
        name="arm_camera",
        parameters=[{
            "use_sim_time": True,
            "config_file": os.path.join(
                path_urc_bringup, "config", "arm_camera_bridge.yaml"
            ),
        }],
        output="screen",
    )

    robot_state_publisher_node = Node(
        package="robot_state_publisher",
        executable="robot_state_publisher",
        name="robot_state_publisher",
        parameters=[{"robot_description": robot_urdf_file, "use_sim_time": True}],
        output="screen",
    )

    covariances_on_imu = Node(
        package="urc_localization",
        executable="urc_localization_CovariancesOnImu",
        name="covariances_on_imu",
        parameters=[
            {
                "use_sim_time": True,
                "imu_input_topic": "/imu/data_raw",
                "imu_output_topic": "/imu/fused",
            }
        ],
        output="screen",
    )

    ground_truth = Node(
        package="urc_localization",
        executable="urc_localization_GroundTruth",
        name="ground_truth",
        parameters=[
            os.path.join(
                get_package_share_directory("urc_localization"), "config", "ground_truth.yaml"
            ),
            {"use_sim_time": True},
        ],
        output="screen",
    )

    covariances_on_gps = Node(
        package="urc_localization",
        executable="urc_localization_CovariancesOnGps",
        name="covariances_on_gps",
        parameters=[
            {
                "use_sim_time": True,
                "gps_input_topic": "/gps",
                "gps_output_topic": "/gps/covariances",
            }
        ],
        output="screen",
    )

    grasp_coordinator = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(
            get_package_share_directory("cartesian_motion_controller"),
            "launch", "grasp.launch.py",
        )),
        launch_arguments={"use_sim_time": "true", "fixed_frame": "world"}.items(),
    )

    launch_autonomy = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(path_urc_bringup, "launch", "autonomy.launch.py")
        ),
        condition=IfCondition(LaunchConfiguration("autonomy")),
    )

    rocker_config = os.path.join(path_urc_bringup, "config", "rocker_control.yaml")
    rocker_tf_broadcaster = Node(
        package="urc_controllers",
        executable="urc_controllers_RockerTfBroadcaster",
        name="rocker_tf_broadcaster",
        parameters=[rocker_config],
        condition=IfCondition(LaunchConfiguration("spawn_rocker_effort_controller")),
        output="screen",
    )
    rocker_effort_pid_node = Node(
        package="urc_controllers",
        executable="urc_controllers_RockerEffortPid",
        name="rocker_effort_pid",
        parameters=[rocker_config],
        output="screen",
    )

    spawn = Node(
        package="ros_gz_sim",
        executable="create",
        output="screen",
        arguments=[
            "-name", "walli",
            "-x", "0",
            "-y", "0",
            "-z", "2.0",
            "-R", "0",
            "-P", "0",
            "-Y", "0",
            "-topic", "robot_description",
        ],
    )

    spawn_cube = Node(
        package="ros_gz_sim",
        executable="create",
        output="screen",
        condition=IfCondition(LaunchConfiguration("add_cube")),
        arguments=[
            "-name", "cube_obstacle",
            "-x", cube_x,
            "-y", cube_y,
            "-z", "1.0",
            "-R", "0.0",
            "-P", "0.0",
            "-Y", "0.0",
            "-file", cube_sdf_path,
        ],
    )

    spawn_incline = Node(
        package="ros_gz_sim",
        executable="create",
        output="screen",
        condition=IfCondition(LaunchConfiguration("add_incline")),
        arguments=[
            "-name", "incline_obstacle",
            "-x", incline_x,
            "-y", incline_y,
            "-z", "0.3",
            "-R", "0.0",
            "-P", incline_pitch_rad,
            "-Y", "0.0",
            "-file", incline_sdf_path,
        ],
    )

    def controller_spawner(name, inactive=False, **kwargs):
        arguments = [
            name,
            "--param-file", controller_config_file_dir,
            "--controller-manager-timeout", "120",
            "--service-call-timeout", "120",
            "--switch-timeout", "60",
        ]
        if inactive:
            arguments.append("--inactive")
        return Node(
            package="controller_manager",
            executable="spawner",
            arguments=arguments,
            output="screen",
            **kwargs,
        )

    load_gripper_controller = controller_spawner("gripper_controller")

    load_joint_state_broadcaster = controller_spawner("joint_state_broadcaster")
    load_swerve_controller = controller_spawner("swerve_controller")
    load_cartesian_motion_controller = controller_spawner(
        "cartesian_motion_controller"
    )
    load_joint_trajectory_controller = controller_spawner(
        "joint_trajectory_controller", inactive=True
    )
    load_rocker_effort_controller = controller_spawner(
        "rocker_effort_controller",
        condition=IfCondition(LaunchConfiguration("spawn_rocker_effort_controller")),
    )

    def after_success(actions):
        def on_exit(event, context):
            if event.returncode == 0:
                return actions
            reason = "Simulation startup failed; inspect the preceding spawn/controller error"
            return [LogInfo(msg=reason), EmitEvent(event=Shutdown(reason=reason))]
        return on_exit

    return LaunchDescription(
        [
            set_arm_resource_path,
            sim_world_arg,
            arm_scale_arg,
            walli_xacro,
            bridge_yaml,
            gripper_gui_arg,
            gui_config_arg,
            monitor_arg,
            monitor_label_arg,
            spawn_rocker_effort,
            autonomy_arg,
            add_cube_arg,
            cube_x_arg,
            cube_y_arg,
            add_incline_arg,
            incline_x_arg,
            incline_y_arg,
            incline_slope_arg,
            gz_sim,
            bridge,
            arm_camera,
            performance_monitor,
            robot_state_publisher_node,
            gripper_telemetry,
            covariances_on_imu,
            covariances_on_gps,
            launch_autonomy,
            spawn,
            spawn_cube,
            spawn_incline,

            RegisterEventHandler(
                OnProcessExit(
                    target_action=spawn,
                    on_exit=after_success([
                        TimerAction(period=5.0, actions=[load_joint_state_broadcaster]),
                        ground_truth,
                    ]),
                )
            ),
            RegisterEventHandler(
                OnProcessExit(
                    target_action=load_joint_state_broadcaster,
                    on_exit=after_success([
                        load_swerve_controller,
                        load_cartesian_motion_controller,
                        load_joint_trajectory_controller,
                        load_rocker_effort_controller,
                        rocker_tf_broadcaster,
                        load_gripper_controller
                    ]),
                )
            ),

            RegisterEventHandler(
                OnProcessExit(
                    target_action=load_gripper_controller,
                    on_exit=after_success([gripper_gui, grasp_coordinator]),
                )
            ),


            RegisterEventHandler(
                OnProcessExit(
                    target_action=load_rocker_effort_controller,
                    on_exit=after_success([rocker_effort_pid_node]),
                )
            ),
        ]
    )
