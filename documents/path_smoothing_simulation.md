# Path-Smoothing Simulation Runbook

Compare only two outputs: the original A* path and the latest accepted smoothing
result (B-spline setup, control-point optimization, local repair when needed,
and final collision/risk checks). Planning-service calls display paths; they do
not command the rover to move.

This assumes `urc_container` is running and its browser desktop is open at
`http://localhost:6060`. Container startup is covered in
[Docker installation](installation/docker_installation.md).

## 0. Sync the reviewed source into the container workspace

The reviewed checkout and the simulation checkout are separate directories:

| Location | Purpose |
| --- | --- |
| Mac: `~/urc-software` | Reviewed code, including staged and unstaged edits |
| Mac: `~/urc_container/rover_ws/src` | Separate clone used for simulation |
| Container: `/home/ubuntu/urc_container/rover_ws/src` | Bind-mounted view of the simulation clone |

Building inside the container does **not** build `~/urc-software`. Matching branch
names do not synchronize uncommitted changes between these clones.

First stop previous Gazebo/autonomy, SLAM, RViz, and waiting service-call commands
with `Ctrl+C` in their terminals. Leave the container running. Rebuilding while
an old planner remains running does not replace that process's loaded code.

Run this block in a **Mac terminal**, not the browser desktop. It backs up the
simulation clone's three affected folders, including untracked files, then
replaces their contents with the reviewed copy. `--delete` applies only within
those three folders; the clone's `.git`, other packages, `external/`, and workspace
`build/`, `install/`, and `log/` are not synchronized.

```bash
reviewed_repo="$HOME/urc-software"
simulation_src="$HOME/urc_container/rover_ws/src"
(
  set -eu
  test -d "$reviewed_repo/urc_path_planning/src"
  test -e "$simulation_src/.git"
  backup_dir="$(mktemp -d "$HOME/urc_container/path-smoothing-backup.XXXXXX")"
  for entry in urc_path_planning urc_nav_common documents; do
    test -d "$reviewed_repo/$entry"
    test -d "$simulation_src/$entry"
    cp -Rp "$simulation_src/$entry" "$backup_dir/$entry"
  done
  printf 'Saved previous simulation sources in: %s\n' "$backup_dir"
  for entry in urc_path_planning urc_nav_common documents; do
    rsync -a --delete "$reviewed_repo/$entry/" "$simulation_src/$entry/"
  done
)
```

Keep the printed backup directory if the simulation clone's older local work is
needed. Repeat this sync whenever the reviewed source changes, then rebuild and
restart. Copying YAML alone cannot add parameters to an older executable.

## 1. Build the synchronized workspace

From this step onward, use terminals inside the **browser desktop**. Each command
block enters and sources the simulation workspace explicitly.

Open a fresh terminal and run:

```bash
cd /home/ubuntu/urc_container/rover_ws &&
source /opt/ros/humble/setup.bash &&
if [ -f install/setup.bash ]; then source install/setup.bash; fi &&
export CMAKE_BUILD_PARALLEL_LEVEL=1 MAKEFLAGS=-j1 &&
colcon build --symlink-install --executor sequential --cmake-force-configure
```

Do not continue if the build fails. This builds both `urc_nav_common`'s updated
GridMap access and the planner's new sources. A successful earlier build of the
other clone does not validate these changes.

## 2. Start Gazebo and autonomy

Open **Browser Terminal 1**:

```bash
cd /home/ubuntu/urc_container/rover_ws &&
source /opt/ros/humble/setup.bash &&
source install/setup.bash &&
ros2 launch urc_bringup sim.launch.py \
  autonomy:=true \
  add_cube:=true \
  cube_x:=2.5 \
  cube_y:=0.0
```

Keep this terminal running. Confirm successful creation of `cube_obstacle` and
that the red cube is visible. Its 2 m width blocks the direct route between the
test start `(0.0, 0.0)` and goal `(4.5, 0.0)`. Gazebo, the bridge, sensor covariance
adapters, traversability mapping, and the planner must remain alive.

## 3. Verify simulator sensors

Open **Browser Terminal 2**:

```bash
cd /home/ubuntu/urc_container/rover_ws &&
source /opt/ros/humble/setup.bash &&
source install/setup.bash &&
timeout 20s ros2 topic echo /clock --once &&
timeout 20s ros2 topic echo /imu/data_raw --once --qos-reliability best_effort &&
timeout 20s ros2 topic echo /imu/fused --once --qos-reliability best_effort &&
timeout 20s ros2 topic echo /scan/points --once --qos-reliability best_effort
```

Each command must print a message. A timeout stops the block; inspect Browser
Terminal 1 and rerun the checks after sensors are ready. Do not continue to SLAM
with missing sensor traffic.

## 4. Start SLAM

Reuse **Browser Terminal 2**:

```bash
cd /home/ubuntu/urc_container/rover_ws &&
source /opt/ros/humble/setup.bash &&
source install/setup.bash &&
ros2 launch urc_slam slam.launch.py rviz:=false
```

Keep it running and wait for `SLAM initialized (roll ..., pitch ...)`. SLAM needs
stable IMU orientation, a LiDAR scan, and the `base_link` sensor transforms before
publishing the `map` frame.

## 5. Open RViz

Open **Browser Terminal 3**:

```bash
cd /home/ubuntu/urc_container/rover_ws &&
source /opt/ros/humble/setup.bash &&
source install/setup.bash &&
ros2 run rviz2 rviz2 \
  -d "$(ros2 pkg prefix urc_bringup)/share/urc_bringup/rviz/autonomy_demo.rviz" \
  --ros-args -p use_sim_time:=true
```

Use fixed frame `map`. Enable `Costmap (traversability_inflated)` and `A* plan`.
The existing `A* plan` display subscribes to `/path` and shows either mode below.
Use `Billboards`, a visible line width, and a Z offset around `0.5` if terrain
hides the path. RViz shows the latest `/path`; save an A* screenshot before
requesting the smoothed result.

## 6. Check planner and costmap readiness

Open **Browser Terminal 4**:

```bash
cd /home/ubuntu/urc_container/rover_ws &&
source /opt/ros/humble/setup.bash &&
source install/setup.bash &&
ros2 pkg prefix urc_path_planning &&
timeout 10s ros2 param get /planner_server smoothing.obstacle_weight &&
timeout 10s ros2 param get /planner_server smoothing.repair.maximum_iterations &&
ros2 service list -t | grep -F '/plan [urc_msgs/srv/GeneratePlan]'
```

The prefix must be
`/home/ubuntu/urc_container/rover_ws/install/urc_path_planning`. Both parameters must
be declared (initial defaults are `0.1` and `50`), and `/plan` must have the shown
service type. Stop if any check fails. Undeclared parameters mean the expected
planner code is not running: repeat sync, build, and restart, and check that only
one `/planner_server` instance is running. A parameter timeout or a service stuck
at `waiting for service to become available...` also needs investigation before
comparing paths; a graph listing alone does not prove that a node is responsive.

Then check that the costmap is publishing the required layer:

```bash
cd /home/ubuntu/urc_container/rover_ws &&
source /opt/ros/humble/setup.bash &&
source install/setup.bash &&
timeout 20s ros2 topic echo /costmap --once --field layers
```

The output must include `traversability_inflated`. If it does not, inspect the
SLAM and traversability-mapping logs before requesting a plan.

## 7. Display the original A* path

In **Browser Terminal 4**:

```bash
cd /home/ubuntu/urc_container/rover_ws &&
source /opt/ros/humble/setup.bash &&
source install/setup.bash &&
ros2 param set /planner_server smoothing.bspline.enabled false &&
ros2 param set /planner_server smoothing.data_weight 0.0 &&
ros2 param set /planner_server smoothing.smoothness_weight 0.0 &&
ros2 param set /planner_server smoothing.obstacle_weight 0.0 &&
ros2 param set /planner_server smoothing.repair.maximum_iterations 0 &&
timeout 60s ros2 service call /plan urc_msgs/srv/GeneratePlan \
  "{start: {header: {frame_id: map}, pose: {position: {x: 0.0, y: 0.0, z: 0.0}, orientation: {w: 1.0}}}, goal: {header: {frame_id: map}, pose: {position: {x: 4.5, y: 0.0, z: 0.0}, orientation: {w: 1.0}}}}"
```

Every parameter command must report success. The service response must contain
`error_code: 0`. Save a screenshot of the raw A* route. Do not proceed after a
parameter failure, service timeout, or planning failure.

## 8. Display the latest smoothed path

In **Browser Terminal 4**, restore the current smoothing settings explicitly:

```bash
cd /home/ubuntu/urc_container/rover_ws &&
source /opt/ros/humble/setup.bash &&
source install/setup.bash &&
ros2 param set /planner_server smoothing.bspline.enabled true &&
ros2 param set /planner_server smoothing.bspline.sample_spacing 0.1 &&
ros2 param set /planner_server smoothing.data_weight 0.5 &&
ros2 param set /planner_server smoothing.smoothness_weight 0.1 &&
ros2 param set /planner_server smoothing.obstacle_weight 0.1 &&
ros2 param set /planner_server smoothing.tolerance 0.001 &&
ros2 param set /planner_server smoothing.maximum_iterations 1000 &&
ros2 param set /planner_server smoothing.maximum_step 0.05 &&
ros2 param set /planner_server smoothing.maximum_samples 20000 &&
ros2 param set /planner_server smoothing.repair.maximum_iterations 50 &&
timeout 60s ros2 service call /plan urc_msgs/srv/GeneratePlan \
  "{start: {header: {frame_id: map}, pose: {position: {x: 0.0, y: 0.0, z: 0.0}, orientation: {w: 1.0}}}, goal: {header: {frame_id: map}, pose: {position: {x: 4.5, y: 0.0, z: 0.0}, orientation: {w: 1.0}}}}"
```

Again require successful parameter changes and `error_code: 0`. The `/path`
display now shows the final result from the latest implementation:

1. Set up a B-spline from the original A* controls.
2. Optimize controls against curve-to-A* anchoring, bending, and costmap risk.
3. Sample the optimized curve and check collisions, maximum cost, and
   distance-weighted average cost against original A*.
4. Attempt bounded local repair if needed, retaining the bending penalty and
   checking the complete output after every trial.
5. Return untouched original A* if repair or smoothing cannot produce an
   acceptable result.

Check Browser Terminal 1 for `Repaired path passed collision and A* risk checks`
or `Keeping original A* path after smoothing...`. `error_code: 0` also covers
fallback: it does not prove smoothing was accepted. A path identical to the A*
screenshot may be the intended fallback. Both risk metrics must remain no worse
than A*, apart from numerical roundoff in the average comparison.

Compare this result with the A* screenshot for corner shape, waypoint spacing,
and obstacle clearance. These are separate requests against a live map, so map
updates can affect the comparison. To test other goals, change the same start
and goal coordinates in both service calls.

The final checks cover the published polyline at planning time. They do not
establish a hard turning-radius limit. Original A* fallback retains its existing
diagonal-corner and out-of-map terrain limitations; keep this comparison in
simulation.

## 9. Shut down

Stop Browser Terminals 4, 3, 2, and 1 with `Ctrl+C`. Stop old launches before
repeating the source sync/build/restart sequence.
