# MPC Controller

`MpcController` implements the package-wide `TrajectoryController` interface.
The follower action server creates it through `TrajectoryFactory` when the
`trajectory_controller` parameter is set to `mpc`. Parameters are in
[`config/mpc_config.yaml`](../../config/mpc_config.yaml).

## Compare MPC with Pure Pursuit on the marsyard terrain

Both controllers follow the same fixed path in the full simulation, with SLAM
providing the `map` frame and the traversability costmap running. The path is
a straight 6 m line from the rover's spawn point, 30° left of its initial
heading, over the default marsyard terrain. Only `ros2` commands and one `awk`
scoring line are needed.

Build the workspace and `source install/setup.bash` in every terminal. Use a
**fresh simulation for each controller** so both start from the same pose.

### 1. Start the stack (terminals 1 and 2)

```bash
# terminal 1
ros2 launch urc_bringup sim.launch.py autonomy:=true
```

```bash
# terminal 2, once the rover has spawned
ros2 launch urc_slam slam.launch.py rviz:=false
```

Wait until `ros2 run tf2_ros tf2_echo map base_link` prints a transform. If
terminal 1 logs `Failed to activate controller`, stop everything and start
again.

### 2. Run one controller (terminal 3)

Set `CONTROLLER` to `pure_pursuit` or `mpc`:

```bash
CONTROLLER=mpc
ros2 topic pub --once /cmd_vel_mode std_msgs/msg/String "{data: autonomous}"
ros2 param set /follower_action_server trajectory_controller $CONTROLLER
```

Build the path: 31 poses, 0.2 m apart, from (0, 0) to (5.196, 3.0):

```bash
POSES=$(awk 'BEGIN{for(i=0;i<=30;i++) printf "{pose: {position: {x: %.3f, y: %.3f}, orientation: {w: 1.0}}},", i*0.1732, i*0.1}')
GOAL="{has_path: true, path: {header: {frame_id: map}, poses: [${POSES%,}]}}"
```

Record the ground-truth pose, send the path, and stop recording when the
result appears:

```bash
ros2 topic echo --csv /ground_truth/odom --field pose.pose.position > gt_$CONTROLLER.csv &
ECHO_PID=$!
ros2 action send_goal --feedback /navigate_to_waypoint urc_msgs/action/NavigateToWaypoint "$GOAL"
kill $ECHO_PID
```

The result should read `SUCCEEDED`.

### 3. Score the run

Cross-track error is the ground-truth distance to the 30° line through the
origin, in metres:

```bash
awk -F, '{d=$1*0.5-$2*0.866; if(d<0)d=-d; n++; s+=d*d; if(d>m)m=d; x=$1; y=$2}
  END{printf "rms %.3f m  max %.3f m  final (%.2f, %.2f)\n", sqrt(s/n), m, x, y}' gt_$CONTROLLER.csv
```

Stop all terminals, then repeat step 2 with the other controller on a fresh
simulation. The goal is at `(5.20, 3.00)`.

### Observed on this branch

Two fresh-simulation runs per controller. Both controllers reached the goal
(`SUCCEEDED`) every time and neither triggered a re-plan. Cross-track error
against the straight 30° line, from ground truth:

| Run | Controller | RMS | Max | Final position |
| --- | --- | --- | --- | --- |
| 1 | `pure_pursuit` | 0.069 m | 0.164 m | (5.14, 3.00) |
| 1 | `mpc` | 0.046 m | 0.101 m | (5.13, 2.95) |
| 2 | `pure_pursuit` | 0.079 m | 0.151 m | (5.11, 2.97) |
| 2 | `mpc` | 0.122 m | 0.411 m | (5.20, 3.04) |

On this terrain the two controllers are close and run-to-run variation (SLAM
drift, rocks under the wheels) is as large as the gap between them, so use the
test to check that MPC completes the path, not to rank the controllers. Other
terrain directions can crash the follower: a 60° line made Pure Pursuit throw
`No intersection found` after the rover drifted about 0.4 m off the path.
