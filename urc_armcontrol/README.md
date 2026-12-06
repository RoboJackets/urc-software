# Cartesian arm packages

For node responsibilities, interfaces, control flow, design rationale, and
debugging decisions, see the [arm engineering guide](read.md).

`ros2 launch urc_bringup sim.launch.py` starts the arm camera bridge node
`/arm_camera`. The simulated camera streams 640×480 RGB images at 30 Hz on
`/arm_camera/image_raw` and calibration on `/arm_camera/camera_info`, using
sensor-data QoS and `arm_camera_optical_frame` (+z forward, +x right, +y down).
In the Gazebo simulation window, expand the **Arm camera** panel using its
title-bar arrow to view `/arm_camera/image_raw`; collapse it again to hide the
feed. If closed, reopen **Image Display** from Gazebo's plugin menu and select
`/arm_camera/image_raw`. The camera looks along the mounted `arm_camera_link` +x axis.
The arm is mounted on the rover's front centerline.
For arm-only Gazebo-world points, start the simulation with
`ros2 launch urc_bringup sim.launch.py publish_ground_truth_tf:=true`. This enables
full 3D `world -> base_link` ground-truth TF, including rover height and tilt.
The default is off so master's SLAM can own `map -> base_link`. Do not enable
ground-truth TF alongside SLAM/EKF; without it, world points need a separate
valid world transform. Navigation's `map` coordinates are relative to the start,
not interchangeable with Gazebo `world` coordinates.

Run `ros2 run cartesian_motion_controller keyboard_arm_control.py` for arm and
gripper controls. Startup waits
for an active arm controller, URDF joint limits, fresh joint feedback, and the
tool transform before commanding the current pose. The keyboard and grasp coordinator default to simulation time. For hardware,
pass `--ros-args -p use_sim_time:=false` to the keyboard and
`use_sim_time:=false` to `grasp.launch.py`.
The keyboard and ground-truth node must share the simulation clock. If point
entry reports a stale/future transform, inspect the reported node and TF times;
a large difference can mean an explicit wall-time override or missing clock
updates. Check with `ros2 param get /keyboard_arm_controller use_sim_time`.
Startup prints `Keyboard ready` after initializing the target. If it keeps
waiting, `Arm not ready` identifies the missing topic, joint feedback age,
out-of-range joint value, TF lookup error, or timestamp mismatch. A brief wait
while ROS subscriptions connect is normal.
Targets remain at the last keyboard command while idle; joint trajectories end
at zero velocity and hold their final position. Stale feedback blocks new arm commands and stops Cartesian target publishing.
Fresh feedback re-seeds the target from the measured pose before resuming. Joint-limit feedback checks allow
only 1e-8 radians/meters of numerical roundoff; FK seed commands are clamped to
the exact URDF bounds. Larger violations still block arm commands and report
the excess. Mode changes wait for controller
confirmation and start from the measured position. `R` requests home in FK or IK jog mode.
Exact-point commands have no distance cap from the measured tool pose. They
validate coordinates, feedback, and frame transforms, but do not perform an IK
reachability or collision check before publishing. Coordinated grasps have their
own reachability validation. IK home must be within `max_cartesian_jump_m`
(0.25 m) of the measured tool pose and also limits orientation changes to
`max_home_rotation_rad` (0.5 rad). FK home uses per-joint `max_joint_home_jump`
limits (0.025 m for joint1; 0.25 rad for each remaining joint). Rejected commands
leave the target unchanged; jog closer before requesting home. These are jump
limits, not collision or reachability checks; coordinated grasps retain their
own approach validation.
The Cartesian controller requires a continuous target stream. After
`command_timeout_s` (0.5 s) without a valid target it latches measured joint
positions and commands zero velocity until a fresh target arrives. The watchdog
uses steady time and requires the controller manager to remain running; a
firmware watchdog is still needed for manager or communication failures.
Tune topics, frames, steps and feedback timeout with ROS parameters; defaults
are in `cartesian_motion_controller/config/keyboard_arm_control.yaml`.
This retains command targets; physical holding still depends on the active
controller and hardware. Use one arm command source at a time.
Accepted IK jog, home, and exact-point commands print `IK sent` after publishing,
including position in meters, the arm base frame, and orientation in degrees.
FK trajectories print `FK sent` with joint targets; grasp requests print
`Grasp point sent`. Idle IK holding does not repeat these messages. These confirm
publication, not controller acceptance or arrival at the target.
Exact-point moves additionally print `Done! IK point reached` once fresh measured tool
feedback is within `point_reached_tolerance_m` (default 0.01 m) of the target.
This confirms position only, not orientation or collision clearance. A new move,
mode change, grasp handoff, or feedback-loss reseed cancels the pending message.

`M` switches FK/IK. In FK, use the normal joint keys plus `O`/`C` to open/close
the gripper; `V` displays gripper telemetry in either arm mode. In IK, `P`
switches between jogging and exact-point entry without switching ROS controllers.
In point mode, press Enter, type `x y z [frame]` in meters, and press Enter again.
For example, `0.3 0.0 0.4` sets an absolute target in `world` by default;
`0.3 0.0 0.4 arm_base_link` explicitly uses arm-relative coordinates.
Change `point_frame` to select another default world frame, such as `map` for
EKF localization.
Entering IK point mode and submitting a point prints both references in meters:
`Rover world position [world] (base_link origin): x=... y=... z=... m` and
`Tool world position [world] (tool0 origin): x=... y=... z=... m`.
Configure `world_frame`, `rover_frame`, and `tool_frame` to select the frames.
Each unavailable or stale transform prints its own warning; the other reference
is still reported when available.
Jogging remains relative to `arm_base_link`, independently of `point_frame`.
Commas are also accepted. The current
orientation target is retained and the gripper does not move. Backspace edits
and Esc cancels. Jog and home keys are disabled in point mode; press `P` to jog
again. Typed input never changes the target until submitted and validated.
Plain point moves transform the coordinate once into the arm base frame; they
use the existing Cartesian controller directly and do not run grasp planning.
A connected, fresh TF chain from `world` to `arm_base_link` is required; missing
transforms reject the command without falling back to arm-relative coordinates.
Plain moves do not remain world-anchored if the rover subsequently moves.

To approach and close automatically, enter `grasp x y z [frame]` instead, with
`grasp.launch.py` running. Grasp status is printed in the keyboard terminal.
Grasp requests preserve the measured tool orientation, as described below.

For a comparison, `keyboard_arm_control_legacy.py` is an exact source copy of
`keyboard_arm_control.py` from commit `661709e`, before the target-hold changes.
Both versions are installed as ROS executables. To run directly without rebuilding,
start one of these from the repository root, with ROS and the workspace sourced:

```bash
python3 urc_armcontrol/src/cartesian_motion_controller/scripts/keyboard_arm_control_legacy.py --ros-args -p use_sim_time:=true
python3 urc_armcontrol/src/cartesian_motion_controller/scripts/keyboard_arm_control.py --ros-args -p use_sim_time:=true
```

Run them in separate trials with a fresh simulation for each, using the same
keys and monitor labels such as `legacy_fk` and `current_fk`. Run only one keyboard
client at a time; both command the same controllers.

| Behavior | Legacy | Current |
| --- | --- | --- |
| Startup | Assumes IK and commands the home pose immediately | Discovers the active controller and seeds a target from fresh feedback |
| Idle IK | Republishes the retained pose at 50 Hz | Same, after validating startup feedback |
| FK commands | Replaces a 0.2-second trajectory at 50 Hz | Sends once per target change, ending at zero velocity |
| Mode switching | Changes local mode before the service responds; IK can reuse an old pose | Waits for confirmation, then seeds the destination mode from feedback |
| Joint feedback | Can seed with missing joints and does not check freshness | Requires complete, finite feedback within limits; stale feedback blocks new arm commands |
| Keyboard state | Keyboard thread changes targets directly | Same layout, with shared targets, feedback and mode state protected by a lock |

The current script keeps the legacy node, keyboard polling, target fields,
controller-switch methods and publishing methods together so fixes can be compared
in one file. Its size reflects that deliberate comparison layout. Shared state is
locked; publishing, logging and service/TF calls happen outside the lock.
The Cartesian IK solver and controller gains are unchanged. The main keyboard
entry point includes `manual_gripper_control.py`; no separate gripper entry point is needed.
The legacy copy deliberately retains its old defects: a rotation key before any
translation can stop the keyboard thread, and Ctrl+C may need a second press
after the thread exits. It starts by requesting home, so its startup behavior
differs from the current client's measured-pose hold.

The CAD arm's `arm_joint_limits` property in `arm_updated.urdf.xacro` supplies
both URDF joint limits and ROS-control position/velocity bounds. Update that
property to keep both interfaces synchronized. The physical ranges, speeds and
effort limits are unchanged; the previous generic ROS-control ±1 bounds are removed.

The current arm uses five joints. `cartesian_motion_controller` receives Cartesian
targets and uses `cartesian_controller_base` for the controller lifecycle and IK.
Both packages are runtime dependencies. The forward-dynamics solver is an IK
algorithm, so it is needed on hardware too; its name does not imply Gazebo-only code.
The other three solver plugins remain available for configuration changes.

`cartesian_controller_handles` provides optional RViz interactive markers. It is
not required by the keyboard or Xbox clients, and its files are marked
`DELETE LATER (Jetson)` for deployments that do not use that interface.

`cartesian_controller_simulation` also owns the shared arm description and meshes.
Do not remove the whole package while the rover description includes its arm model.
Its standalone test assets and `urc_bringup/launch/arm_sim.launch.py` are marked for
later removal. Keyboard and Xbox control are operator tools, not disposable tests.
Local diagnostic scripts under `tools/arm_diagnostics/` are ignored by Git.

The cleanup removed the unused MuJoCo keyframe XML, obsolete force/compliance
configuration and transform helpers, a duplicate matrix alias, and duplicate
compilation of the IK base implementation. Controller gains, limits, solver
selection, active URDF geometry, and navigation behavior were retained.

## Coordinated grasping

The rover simulation starts the grasp
coordinator automatically. Start one keyboard client in a sourced terminal:

```bash
ros2 run cartesian_motion_controller keyboard_arm_control.py --ros-args -p use_sim_time:=true
```

For other bringup flows that do not start the coordinator, run
`ros2 launch cartesian_motion_controller grasp.launch.py` separately. Use only
one coordinator at a time.

Select IK with `M` and wait for `Keyboard ready`. Press `P`, then Enter, and type
`grasp x y z [frame]` for the desired center between the fingers. External clients
can also send targets using `geometry_msgs/msg/PointStamped` on `/grasp/point`.
A point request preserves the measured tool orientation. For an explicit
orientation, send `geometry_msgs/msg/PoseStamped` on `/grasp/target` with a unit
quaternion. For example, replace these coordinates with a measured object center:

```bash
ros2 topic pub --once /grasp/point geometry_msgs/msg/PointStamped "{header: {frame_id: world}, point: {x: 0.6, y: 0.0, z: 0.5}}"
ros2 topic echo /grasp/status
```

Zero request timestamps use the latest transform; nonzero timestamps must be
recent. Targets are anchored in `world` by default; select another stationary
frame with `fixed_frame:=map` if appropriate for your localization setup.
The coordinator opens the claw, moves to a pre-grasp pose behind the target
along tool +Z, approaches in short steps, waits for settling, and closes slowly.
Both fingers must report contact continuously before success. Empty closure,
one-sided or lost contact, stale feedback, rover movement, and stage timeouts
stop the sequence and report a failure. Fresh arm and gripper position/speed
feedback is always required. The temporary `require_contact_feedback: false`
default allows opening, approach, and slow closure with unavailable force
readings. Bilateral measured contact is still required for success; closing fully
without force feedback reports an unconfirmed grasp failure. Set the parameter
to `true` to restore strict contact-feedback readiness validation.

The keyboard grants command ownership only in IK mode. During a grasp, arm keys
are blocked; `M` cancels before switching to FK. Manual `O`/`C` gripper commands
are available in FK only, and `V` still displays telemetry. The gripper controller
stays active across modes. Explicit cancellation is also available:

```bash
ros2 service call /grasp/cancel std_srvs/srv/Trigger '{}'
```

On completion or cancellation, fresh measured arm pose and gripper width become
the hold targets before returning keyboard ownership. If feedback is unavailable,
the last controller command remains; this software cancellation is not an
emergency stop. A coordinator crash expires its keyboard ownership lease.
Run only one keyboard client and no competing RViz, Xbox, legacy keyboard, or
trajectory publishers during coordinated control.

Before moving, a bounded numerical IK check evaluates the grasp and approach
waypoints against URDF joint limits. If necessary, a bounded planar search prints
`move <x, y, 0> m` in `base_link`, the suggested rover translation with unchanged
yaw. It never commands the rover. The result is the nearest feasible sampled
translation, not a guaranteed minimum; numerical search failure does not prove
that a target is unreachable. After moving, resend the target in the stationary
frame. Height and orientation constraints may prevent a planar solution.

Parameters are in `cartesian_motion_controller/config/grasp_coordinator.yaml`.
The current five-joint arm cannot achieve every requested orientation. Planning
checks kinematic feasibility only: it does not check self-collision, obstacles,
terrain, or stability. Gripper dimensions, `tool0` placement, and the default
contact threshold are prototype simulation values requiring physical validation.

Grasp rejection messages identify missing or stale feedback and inactive controllers.
Finger contact sensors require the Gazebo Contact system; the default Mars yard
world loads it. Missing or stale contact data is unknown (`NaN`), while fresh
zero force means the fingers are not touching anything.
Gazebo Fortress contact messages are event-driven: an untouched sensor may
remain silent instead of sending a zero-force heartbeat. The temporary readiness
bypass permits that case without replacing unknown forces with fabricated zeros.
