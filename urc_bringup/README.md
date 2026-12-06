# URC Bringup

`urc_bringup` composes rover subsystems into launchable ROS 2 configurations.
The nodes it starts are implemented and configured by their owning packages.

## Launching

| Command | Purpose |
| --- | --- |
| `ros2 launch urc_bringup sim.launch.py` | Rover simulation with ground-truth TF and controllers |
| `ros2 launch urc_bringup autonomy.launch.py` | Planning, trajectory following, navigation coordination, and traversability mapping |
| `ros2 launch urc_bringup base_station.launch.py` | Joystick control and base-station GNSS |
| `ros2 launch urc_bringup rocker_effort_pid.launch.py` | Standalone rocker effort PID |

There is currently no single launch file for complete physical-rover bringup.
The base-station launch requires `ublox_dgnss` and the configured receiver.

## Simulation

The rover launch starts the grasp coordinator automatically after the gripper
controller loads. Start the keyboard client separately and select IK to use
`grasp x y z`; do not also start `grasp.launch.py` alongside this launch.

Ground-truth odometry uses master's settled-start convention by default: it
waits for the rover to settle, subtracts the starting position and yaw, and keeps
height, roll, and pitch relative to that frame. Ground-truth TF is off so SLAM
can own `map -> base_link` without a competing parent.
For arm-only tests using Gazebo `world` coordinates, launch with
`publish_ground_truth_tf:=true`; this restores raw `world -> base_link` TF.
Do not enable it while SLAM or an EKF also owns `base_link`. The autonomy demo
explicitly keeps ground-truth TF disabled.

The default simulation uses `marsyard2020.sdf`. Enable the autonomous navigation
stack when needed:

```bash
ros2 launch urc_bringup sim.launch.py autonomy:=true
```

The simulation activates the rocker effort controller, publishes mean rocker
angle from joint states, and starts the effort PID after its controller activates.
Set `spawn_rocker_effort_controller:=false` to disable the complete rocker loop.
Simulation gains and topics are in `config/rocker_control.yaml`.

Use `ros2 launch urc_bringup sim.launch.py --show-args` for the complete set of
world, robot, controller, and simulation options.

`autonomy_demo.launch.py` adds SLAM (which provides `map → base_link`,
`/fromLL` and the costmap input) and drives a demo route. To run missions from
the base-station dashboard instead, disable the demo route and start rosbridge:

```bash
ros2 launch urc_bringup autonomy_demo.launch.py waypoint_mission:=false rosbridge:=true rviz:=false
```


### Performance monitoring

Start a labeled performance log with the simulation:

```bash
ros2 launch urc_bringup sim.launch.py monitor:=true monitor_label:=baseline
```

Or attach to any running simulation, including the standalone arm:

```bash
ros2 run urc_bringup sim_monitor.py --label camera_open --duration 60
```

Before rebuilding, the same monitor runs directly from the repository with
`python3 urc_bringup/scripts/sim_monitor.py --label baseline`. Source ROS and the
workspace first. Ctrl+C stops recording. CSV and JSON summaries are saved under
`/tmp/urc_sim_monitor`; use `--output-dir` for persistent storage. Empty CSV cells
mean unavailable, not zero. Topic and tracking parameters are in
`config/sim_monitor.yaml` and can be overridden using `--ros-args`.

The CSV records wall-time real-time factor estimated from `/clock`, received
joint/camera/lidar rates in wall and simulation time, stream gaps, active arm
mode, IK position/orientation error, FK final-target joint error, observed arm
settling time, and host/Gazebo/monitor CPU usage. Linear joint errors use metres;
other joint errors use radians. Host CPU is normalized across all CPUs; process
CPU uses one logical CPU as 100%. Gazebo CPU sums matching local processes,
including other running Gazebo instances.

The **Viewport FPS** overlay in Gazebo measures GUI render-event rate. That value
is shown in the GUI and is not exported by this built-in plugin to the CSV.
CSV camera FPS counts delivered arm-camera messages, not viewport frames.
Arm settling measures changed command to feedback within configured tolerances
for a dwell period; it does not measure solver execution time, keyboard latency,
or trajectory acceptance. Start monitoring before issuing arm commands. IK
errors require `solver.publish_state_feedback: true`, as configured in the rover
simulation. Missing feedback leaves those measurements unavailable. Clock pauses,
missing data and resets are marked; a paused simulation can show `clock_idle`.

For a comparison, record 60 seconds idle, 60 seconds orbiting the viewport, and
60 seconds operating the arm, using separate labels. Compare RTF and joint rates
alongside the viewport overlay: low viewport FPS with RTF near 1 suggests a GUI
bottleneck; falling RTF indicates simulation slowdown too. Use `glxinfo -B` to
check the OpenGL renderer; `llvmpipe`/`softpipe` indicate software rendering.
The monitor uses bounded counters and reads images as serialized payloads without
decoding; `--skip-images` avoids receiving image payloads for lower-overhead runs.

## Configuration

- `config/sim_config.yaml` defines the Gazebo-to-ROS bridges for clock, laser,
  IMU, GPS, point-cloud, and ground-truth data.
- `config/test_controllers.yaml` configures the controllers loaded by the
  simulation.
