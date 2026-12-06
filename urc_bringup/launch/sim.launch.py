import os
from launch import LaunchDescription
from launch.actions import (
    AppendEnvironmentVariable,
    DeclareLaunchArgument,
    ExecuteProcess,
    IncludeLaunchDescription,
    RegisterEventHandler,
    TimerAction,
    EmitEvent,
    LogInfo,
)
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.conditions import IfCondition, UnlessCondition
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

    resource_paths = [
        os.path.dirname(path_arm),
        os.path.join(path_urc_bringup, "models"),
        os.path.join(path_urc_hw_description, "models"),
        os.path.join(path_urc_hw_description, "world"),
    ]
    set_resource_paths = [
        AppendEnvironmentVariable(name, path)
        for name in ("IGN_GAZEBO_RESOURCE_PATH", "GZ_SIM_RESOURCE_PATH")
        for path in resource_paths
    ]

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

    add_aruco_tag_arg = DeclareLaunchArgument(
        "add_aruco_tag",
        default_value="false",
        description="Spawn an ArUco test tag in simulation",
    )

    aruco_tag_x_arg = DeclareLaunchArgument(
        "aruco_tag_x",
        # The camera on this rover looks toward negative X at rover_yaw=0.
        default_value="4.0",
        description="X position for ArUco tag",
    )

    aruco_tag_y_arg = DeclareLaunchArgument(
        "aruco_tag_y",
        default_value="0.0",
        description="Y position for ArUco tag",
    )

    aruco_tag_z_arg = DeclareLaunchArgument(
        "aruco_tag_z",
        # Keep the visual above the uneven Marsyard surface. It is still in
        # the camera's vertical field of view at the default 4 m distance.
        default_value="2.0",
        description="Z position for the marker base above the terrain",
    )

    aruco_tag_yaw_arg = DeclareLaunchArgument(
        "aruco_tag_yaw",
        # Face the marker toward the camera looking from negative X.
        default_value="1.57079632679",
        description="Yaw of the ArUco tag in radians",
    )

    add_rock_pick_arg = DeclareLaunchArgument(
        "add_rock_pick",
        default_value="false",
        description="Drop a rock pick hammer in front of the camera for YOLO testing",
    )

    rock_pick_x_arg = DeclareLaunchArgument(
        "rock_pick_x",
        default_value="2.0",
        description="X position for the rock pick",
    )

    rock_pick_y_arg = DeclareLaunchArgument(
        "rock_pick_y",
        default_value="0.0",
        description="Y position for the rock pick",
    )

    rock_pick_yaw_arg = DeclareLaunchArgument(
        "rock_pick_yaw",
        default_value="0.785",
        description="Yaw of the rock pick in radians",
    )

    rover_yaw_arg = DeclareLaunchArgument(
        "rover_yaw",
        default_value="0.0",
        description="Yaw of the rover at spawn",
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
    aruco_tag_x = LaunchConfiguration("aruco_tag_x")
    aruco_tag_y = LaunchConfiguration("aruco_tag_y")
    aruco_tag_z = LaunchConfiguration("aruco_tag_z")
    aruco_tag_yaw = LaunchConfiguration("aruco_tag_yaw")
    rover_yaw = LaunchConfiguration("rover_yaw")
    rock_pick_x = LaunchConfiguration("rock_pick_x")
    rock_pick_y = LaunchConfiguration("rock_pick_y")
    rock_pick_yaw = LaunchConfiguration("rock_pick_yaw")
    cube_sdf_path = os.path.join(
        path_urc_hw_description, "world", "obstacles", "large_cube.sdf"
    )
    incline_sdf_path = os.path.join(
        path_urc_hw_description, "world", "obstacles", "incline_plane.sdf"
    )
    aruco_tag_sdf_path = os.path.join(path_urc_bringup, "models", "aruco_tag_0", "model.sdf")
    rock_pick_sdf_path = os.path.join(path_urc_bringup, "models", "rock_pick", "model.sdf")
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

    aruco_detector_node = Node(
        package="urc_bringup",
        executable="aruco_detector.py",
        name="aruco_detector",
        output="log",
        parameters=[
            {
                "marker_size": 0.375,
                "target_frame": "base_link",
                "world_frame": "map",
                "robot_world_frame": "base_link",
                "center_offset_xyz": [0.0, 0.0, 0.0],
                "camera_frame_convention": "auto",
                "use_sim_time": True,
            }
        ],
    )

    robot_state_publisher_node = Node(
        package="robot_state_publisher",
        executable="robot_state_publisher",
        name="robot_state_publisher",
        parameters=[{"robot_description": robot_urdf_file, "use_sim_time": True}],
        output="screen",
    )

    sim_status_light = Node(
        package="urc_hw_description",
        executable="urc_hw_description_SimStatusLight",
        name="sim_status_light",
        parameters=[
            os.path.join(path_urc_hw_description, "config", "sim_status_light.yaml")
        ],
        output="screen",
    )

    # Rear status light starts blue (teleoperation), per the URC rules
    initial_status_light = ExecuteProcess(
        condition=UnlessCondition(LaunchConfiguration("autonomy")),
        cmd=[
            "ros2", "topic", "pub", "--once",
            "/command/status_light",
            "urc_msgs/msg/StatusLightCommand",
            "{color: 0, state: 1}",
        ],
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

    publish_ground_truth_tf_arg = DeclareLaunchArgument(
        "publish_ground_truth_tf", default_value="false",
        description="Arm-only: publish world -> base_link; disable when SLAM/EKF owns base_link",
    )
    ground_truth = Node(
        package="urc_localization",
        executable="urc_localization_GroundTruth",
        name="ground_truth",
        parameters=[
            os.path.join(
                get_package_share_directory("urc_localization"), "config", "ground_truth.yaml"
            ),
            {
                "use_sim_time": True,
                "relative_to_first_pose": True,
                "publish_tf": ParameterValue(
                    LaunchConfiguration("publish_ground_truth_tf"), value_type=bool),
            },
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
        launch_arguments={"use_sim_time": "true"}.items(),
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
            "-Y", rover_yaw,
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

    spawn_aruco_tag = Node(
        package="ros_gz_sim",
        executable="create",
        output="screen",
        condition=IfCondition(LaunchConfiguration("add_aruco_tag")),
        arguments=[
            "-name", "aruco_tag_0",
            "-x", aruco_tag_x,
            "-y", aruco_tag_y,
            "-z", aruco_tag_z,
            "-R", "0.0",
            "-P", "0.0",
            "-Y", aruco_tag_yaw,
            "-file", aruco_tag_sdf_path,
        ],
    )

    delayed_spawn_aruco = TimerAction(period=5.0, actions=[spawn_aruco_tag])

    # Dropped from above the terrain so it comes to rest on the uneven ground.
    spawn_rock_pick = Node(
        package="ros_gz_sim",
        executable="create",
        output="screen",
        condition=IfCondition(LaunchConfiguration("add_rock_pick")),
        arguments=[
            "-name", "rock_pick",
            "-x", rock_pick_x,
            "-y", rock_pick_y,
            "-z", "2.0",
            "-R", "0.0",
            "-P", "0.0",
            "-Y", rock_pick_yaw,
            "-file", rock_pick_sdf_path,
        ],
    )

    delayed_spawn_rock_pick = TimerAction(period=5.0, actions=[spawn_rock_pick])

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
            *set_resource_paths,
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
            publish_ground_truth_tf_arg,
            add_cube_arg,
            cube_x_arg,
            cube_y_arg,
            add_incline_arg,
            incline_x_arg,
            incline_y_arg,
            incline_slope_arg,
            add_aruco_tag_arg,
            aruco_tag_x_arg,
            aruco_tag_y_arg,
            aruco_tag_z_arg,
            aruco_tag_yaw_arg,
            rover_yaw_arg,
            add_rock_pick_arg,
            rock_pick_x_arg,
            rock_pick_y_arg,
            rock_pick_yaw_arg,
            gz_sim,
            bridge,
            arm_camera,
            performance_monitor,
            robot_state_publisher_node,
            aruco_detector_node,
            sim_status_light,
            initial_status_light,
            gripper_telemetry,
            covariances_on_imu,
            covariances_on_gps,
            launch_autonomy,
            spawn,
            spawn_cube,
            delayed_spawn_aruco,
            delayed_spawn_rock_pick,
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
