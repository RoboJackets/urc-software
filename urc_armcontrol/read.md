# Arm and gripper control: engineering guide

The arm system turns an operator's intention into controller targets, then uses
measured state to decide what to publish next and what result to report. To debug
it, keep four questions separate:

1. **Intent:** what point, joint position, orientation, or grasp was requested?
2. **Ownership:** which controller and command source are allowed to act?
3. **Tracking:** are the measured joints/tool moving toward the target?
4. **Outcome:** was a point reached, or was an object actually held?

A published command answers the first question. It does not establish the other
three. This distinction explains why the system has several feedback checks and
why `IK sent`, `Done!`, and grasp success mean different things.

This guide describes the current rover simulation and keyboard/grasp code. It
also identifies limitations that matter when changing the design or deploying
the same interfaces on hardware. The shorter [README](README.md) remains the
operational entry point; the [YOLO guide](../urc_perception/read.md) explains the
perception boundary upstream of a future autonomous grasping system.

## 1. Architecture: nodes, libraries, and controllers are different things

```mermaid
flowchart TD
    Keys["Operator terminal"] --> Keyboard["keyboard_arm_controller"]
    Keyboard -->|"IK: PoseStamped"| Cartesian["cartesian_motion_controller"]
    Keyboard -->|"FK: JointTrajectory"| Joint["joint_trajectory_controller"]
    Keyboard -->|"FK manual gripper: JointTrajectory"| Gripper["gripper_controller"]
    Keyboard -->|"explicit grasp: PointStamped"| Grasp["grasp_coordinator"]
    Keyboard <-->|"ownership lease / cancel"| Grasp
    Grasp -->|"arm approach targets"| Cartesian
    Grasp -->|"open / close targets"| Gripper
    Cartesian --> Hardware["ros2_control hardware / Gazebo"]
    Joint --> Hardware
    Gripper --> Hardware
    Hardware -->|"joint states"| State["joint_state_broadcaster + robot_state_publisher"]
    State -->|"joint feedback + tool TF"| Keyboard
    State -->|"joint feedback + tool TF"| Grasp
    Gripper -->|"controller state"| Telemetry["gripper_telemetry"]
    Contacts["Gazebo finger contact sensors + bridge"] --> Telemetry
    Telemetry -->|"GripperTelemetry"| Keyboard
    Telemetry -->|"GripperTelemetry"| Grasp
```

| Owner / runtime entity | Kind | Responsibility |
| --- | --- | --- |
| `cartesian_motion_controller/keyboard_arm_control.py`, node `keyboard_arm_controller` | Interactive ROS node | Terminal input, readiness checks, target seeding, FK/IK switching, exact-point entry, completion reporting, grasp ownership service. |
| `ManualGripperControl` in `manual_gripper_control.py` | Python component inside the keyboard node | Queue O/C/V requests, read gripper limits/feedback, publish manual trajectories from the executor. It is not another process to launch. |
| `KeyboardGraspControl` inside the keyboard script | Ownership component inside the keyboard node | Grant/renew/release a grasp lease; block manual commands while grasping; request cancellation before a mode switch. |
| `cartesian_motion_controller` | ros2_control controller plugin in controller manager | Track a tool pose using the arm model, PD feedback, and an iterative IK solver; write joint interface commands; hold when its input stream expires. |
| `joint_trajectory_controller` | ros2_control controller plugin | Execute keyboard joint-space trajectories for the five arm joints. |
| `gripper_controller` | Separate joint trajectory controller plugin | Move `left_finger_joint`; the right finger follows the model's mimic relationship. It remains active when FK/IK arm controllers switch. |
| `cartesian_motion_controller/grasp_coordinator.py`, node `grasp_coordinator` | ROS node | Validate/plan grasps, acquire keyboard ownership, open, approach, settle, close, report results, and release ownership. |
| `arm_reachability.py` | Hardware-independent algorithm module | Read the serial arm chain from URDF, compute forward poses, solve bounded feasibility problems, estimate rover repositioning. |
| `cartesian_controller_simulation/gripper_telemetry.py`, node `gripper_telemetry` | Simulation feedback adapter | Derive opening width/speed from controller state and force/pressure from contact events. It does not move the fingers. |
| `urc_bringup`, `urc_hw_description`, `urc_localization`, `urc_slam` | Composition, geometry, localization | Start controllers and feedback nodes, define the robot and sensors, and establish external reference frames. |

A controller plugin is not a standalone Python node. Controller manager loads it,
claims joint interfaces for it, and invokes its update loop. The Python keyboard
publishes desired motion; it does not directly write motor commands.

### Why gripper control does not need another IK solver

The arm's five independent joints determine `tool0`. The two fingers slide
symmetrically around that grasp reference. Their opening is a separate scalar:

```text
opening width = 2 * left_finger_joint position
finger target = requested opening width / 2
```

The URDF keeps the finger joints out of the `arm_base_link -> tool0` kinematic
chain. Coordinated grasping therefore solves the **arm pose**, then commands the
**opening width**. A finger-width command does not require a new spatial IK chain.
A separate coordinator is still useful because sequencing and command ownership
are different responsibilities from kinematics.

## 2. Physical model, units, and frames

### Joint-space contract

The current keyboard expects `joint1` through `joint5`:

- `joint1` is prismatic: position in **meters**.
- `joint2`–`joint5` are revolute: position in **radians**.
- The gripper's commanded finger joint is prismatic: position in **meters**.

Limits come from `/robot_description`. Do not compare a radian value with a
prismatic limit or interpret every FK key increment as the same physical speed.
The current `joint_step` parameter is numerically shared across these joint types;
its default is **0.05**, meaning 5 cm for joint1 but 0.05 rad for the others.

The UI calls direct joint control **FK mode**. That is a command convention,
not a claim that forward kinematics is only calculated in that mode. Forward
kinematics is also used to derive the measured tool pose during IK.

### Frame ownership after the navigation merge

```text
Navigation: map -> base_link -> arm_base_link -> ... -> tool0
Arm-only:   world -> base_link -> arm_base_link -> ... -> tool0
```

The second chain is available when ground-truth TF is explicitly enabled.
`map` is navigation's start-relative frame; `world` is Gazebo's absolute frame.
Subtracting rover XYZ is insufficient to convert between frames when the rover
is tilted or rotated. The correct operation is a rigid transform:

```text
p_arm = R_arm_from_source * p_source + translation_arm_from_source
```

Current ground-truth odometry follows master's settled-start convention. It
subtracts initial translation/yaw and preserves 3D relative motion. Its `map`
label does **not** make it a TF publisher or establish `world == map`.

By default SLAM can own `map -> base_link`; ground-truth TF is **off** to avoid
two parents for the same child. For an arm-only Gazebo-world experiment:

```bash
ros2 launch urc_bringup sim.launch.py publish_ground_truth_tf:=true
```

Do not use that option while SLAM/EKF also owns `base_link`. World-coordinate
point/grasp requests require this arm-only chain or another valid world
transform. For navigation-frame arm work, choose a consistent `point_frame`,
reference-display `world_frame`, and grasp `fixed_frame` such as `map`; changing
only a prompt label does not create TF connectivity.

The displayed rover reference is the `base_link` origin. The tool reference is
`tool0`, not the rover origin and not the camera lens. The arm camera's mounting
link is `arm_camera_link`; its ROS optical frame is `arm_camera_optical_frame`.
The rover camera has separate `camera_link`/`camera_optical_frame` names.

## 3. Interfaces: what enters and leaves each boundary

These are current default names. YAML and launch overrides can change them.

| Interface | Type | Producers / consumers and meaning |
| --- | --- | --- |
| `/robot_description` | `std_msgs/msg/String` | Robot state publisher supplies URDF; keyboard/gripper/coordinator read geometry and limits. Subscribers request transient-local durability so late startup can receive the description. |
| `/joint_states` | `sensor_msgs/msg/JointState` | Joint-state broadcaster supplies measured positions; keyboard/coordinator validate them. Sensor-data QoS is used. |
| `/tf`, `/tf_static` | TF interfaces | Robot state publisher and the chosen localization source provide measured tool/reference transforms. |
| `/cartesian_motion_controller/target_frame` | `geometry_msgs/msg/PoseStamped` | Keyboard **or** coordinator publishes a pose in `arm_base_link`. The Cartesian controller does not transform arbitrary request frames. |
| `/joint_trajectory_controller/joint_trajectory` | `trajectory_msgs/msg/JointTrajectory` | Keyboard publishes the five arm-joint targets in FK mode. |
| `/gripper_controller/joint_trajectory` | `trajectory_msgs/msg/JointTrajectory` | Manual gripper or coordinator publishes the commanded finger position. |
| `/gripper_controller/controller_state` | `control_msgs/msg/JointTrajectoryControllerState` | Gripper controller feedback used by telemetry to obtain measured finger position/velocity. |
| `/gripper/left_contact`, `/gripper/right_contact` | `ros_gz_interfaces/msg/Contacts` | Gazebo bridge supplies finger contact events to telemetry. |
| `/gripper/telemetry` | `urc_msgs/msg/GripperTelemetry` | Measured opening width/speed, left/right forces, and nominal pressures. Missing contact readings can be NaN while width remains valid. |
| `/grasp/point` | `geometry_msgs/msg/PointStamped` | A grasp-center request; coordinator supplies the current measured tool orientation. |
| `/grasp/target` | `geometry_msgs/msg/PoseStamped` | Explicit grasp pose; orientation must be a finite unit quaternion. |
| `/grasp/status` | `std_msgs/msg/String` | Coordinator progress, rejection, planning failure, reposition suggestion, cancellation, or terminal result. Transient-local status publisher. |
| `/arm/grasp_control` | `std_srvs/srv/SetBool` | Coordinator requests/renews ownership with true and releases it with false; keyboard implements the service. |
| `/grasp/cancel` | `std_srvs/srv/Trigger` | Stop a coordinated sequence and arrange ownership release. |
| `/controller_manager/list_controllers` | `controller_manager_msgs/srv/ListControllers` | Determine which controllers are actually active. |
| `/controller_manager/switch_controller` | `controller_manager_msgs/srv/SwitchController` | Keyboard requests an FK/IK controller transition. |

Both joint trajectory controllers expose their standard controller interfaces,
but this keyboard/coordinator sends topic trajectories rather than managing
`FollowJointTrajectory` action goals. There is no request ID/action result
associated with a plain Cartesian point stream.

## 4. Bringup and parameter ownership

The rover launch starts the model, joint-state feedback, arm controllers, gripper
controller, camera bridge, and telemetry. The grasp coordinator is included after
the gripper spawner reports success. The keyboard remains a separate interactive
process: it needs a terminal and should have one human command source.

Initially the Cartesian arm controller is active, the arm joint trajectory
controller is loaded inactive, and the gripper controller is active. A gripper
controller being active means it can execute commands; it does not mean a grasp
sequence is running or that keyboard manual commands are permitted in IK.

| Configuration owner | What belongs there |
| --- | --- |
| [`keyboard_arm_control.yaml`](src/cartesian_motion_controller/config/keyboard_arm_control.yaml) | Operator steps, rates, topics/frames, freshness limits, point-arrival tolerance, home limits, ownership lease, manual-gripper settings. |
| [`grasp_coordinator.yaml`](src/cartesian_motion_controller/config/grasp_coordinator.yaml) | Approach geometry, planning budget, settling, force criteria, closure speed, controller/ownership timeouts, readiness bypass. |
| [`test_controllers.yaml`](../urc_bringup/config/test_controllers.yaml) | Rover's controller interfaces, joint lists, Cartesian gains/iterations and command timeout. The standalone arm has its own controller YAML. |
| URDF/xacro | Actual joints, limits, axes, mimic relationship, tool/camera mounting, contact sensor names. A YAML limit does not rewrite physical geometry. |
| Localization/SLAM configuration | Who owns base TF and how external coordinates are defined. |

The grasp launch explicitly loads its YAML. Running
`ros2 run cartesian_motion_controller keyboard_arm_control.py` uses declared code
defaults and explicit ROS arguments; it does **not** automatically load the
keyboard YAML merely because that file is installed. To apply edits to that file:

```bash
ros2 run cartesian_motion_controller keyboard_arm_control.py --ros-args \
  --params-file "$(ros2 pkg prefix cartesian_motion_controller)/share/cartesian_motion_controller/config/keyboard_arm_control.yaml"
```

The ordinary rover launch already includes the coordinator: do not also start a
second `grasp.launch.py`. That launch remains useful in other bringup flows.
Keyboard and coordinator default to simulation time; real hardware normally
requires an explicit `use_sim_time:=false` and matching clocks across feedback
and TF. Topic remapping alone cannot repair a timestamp or geometry mismatch.

## 5. Keyboard state, control intent, and measured-state seeding

### Startup is a readiness transition

The keyboard waits for one active arm controller, the expected URDF joint limits,
fresh measured positions, and, for IK, a tool transform consistent with joint
feedback. It initializes the target **from measurement**, then prints
`Keyboard ready`. Starting from a hardcoded home target would move the arm merely
because an operator opened a terminal; seeding avoids that behavior.

The same reasoning applies after a successful controller switch, stale-feedback
recovery, or grasp ownership release. The next target is re-seeded from measured
state rather than replaying an old desired state that the robot may no longer
occupy.

### Modes and keys express two different kinds of change

| Input | What changes |
| --- | --- |
| `M` | Switches which arm controller owns the joint interfaces: Cartesian IK versus joint-space FK. |
| `P` in IK | Changes the input method between incremental jogging and typed point entry; the active controller stays Cartesian. |
| IK `W/S`, `A/D`, `Q/E` | Add/subtract X/Y/Z increments in `arm_base_link`; default 5 mm per key event. |
| IK `T/G`, `F/H` | Increment pitch/yaw by 0.03 rad. Rotation composition makes these tool-local increments, not fixed world-axis rotations. |
| FK key pairs | Change joint1–joint5 target positions, clamped to URDF limits. |
| `R` | Request a guarded home target in FK or IK jog mode. It is not an unconditional recovery/reset of hardware. |
| FK `O/C` | Queue symmetric gripper opening/closing increments; IK does not permit manual O/C commands. |
| `V` | Print gripper telemetry in either arm mode. |
| Enter in IK point mode | Begin editing a point request; Enter submits, Escape cancels, Backspace edits. |

The terminal reader consumes escape sequences so arrow-key bytes are not
interpreted as jog/gripper letters. Keyboard edits happen in a separate thread;
ROS publishing, service calls, and manual-gripper request processing happen in
the executor. Target/state access uses locks and snapshots so ROS operations do
not occur while the keyboard target lock is held.

Manual O/C commands use opening-width steps; they do not implement an automatic
contact stop or force limit. Contact-based closure decisions belong to the grasp
coordinator, not the trajectory controller or telemetry adapter.

The implementation still has several interacting state flags; it is not a
complete formal state machine. When debugging a blocked key, inspect active
controller, pending switch, seeded target, feedback health, point-entry state,
and grasp ownership before changing bindings.

### Controller switching is ownership, not a label

The keyboard discovers controller states and requests a strict switch. It pauses
normal publication during switching, then re-seeds on success. A rejected switch
causes rediscovery because the controller manager may have partially changed
states. The gripper controller is not included in the FK/IK switch.

Requests are asynchronous, keeping the publish timer from waiting on a service.
However, the current keyboard has no independent client-side watchdog for a
service future that never completes. The switch request's 5 s manager timeout
is not a guarantee that a response reaches this client. A permanently pending
switch should first be investigated at the service/controller-manager boundary.

## 6. Trace an exact IK point from typing to `Done!`

For `x y z [frame]`, the default frame is `world`. Coordinates are absolute in
that named frame, not an offset from the rover/tool. The parser accepts commas,
requires three finite numbers, and preserves the frame's spelling/case.

1. The keyboard queues the parsed request. The executor processes it only in
   ready IK point mode, without a switch or grasp owner.
2. Rover and tool reference XYZ are printed independently in `world_frame`.
   Failure to print one reference does not fabricate coordinates for it.
3. TF converts the point into `arm_base_link` using the latest transform. Dynamic
   transform timestamps must be recent; zero-stamped static transforms are
   treated separately.
4. The point replaces the desired Cartesian position. The current **target**
   orientation is preserved; ordinary point entry does not choose a new grasp
   orientation or re-sample orientation from the measured tool.
5. A `PoseStamped` target is published and `IK sent` confirms publication. The
   keyboard continues publishing the retained target at **50 Hz**, including
   while no key is pressed.
6. Fresh measured `arm_base_link <- tool0` TF is compared with the accepted point.
   It must also be consistent with the joint-state timestamp. At position error
   at most `point_reached_tolerance_m` (**0.01 m**), print
   `Done! IK point reached [...]` once for that goal.

`Done!` is a **position-tolerance crossing**, not orientation verification, a
settling/velocity check, a grasp result, or a safety certificate. There is no
required dwell time. The target stream continues holding afterward. A new point,
jog, controller change, grasp takeover, or feedback-loss reseed cancels/replaces
the old pending arrival notification as appropriate.

Ordinary typed points have **no gripper-distance cap and no numerical reachability
precheck**. The earlier 0.25 m cap was removed because distance from the current
pose is not the same as robot reachability. `max_cartesian_jump_m` still applies
to **IK home only**. An infeasible typed target can remain commanded indefinitely
without ever producing `Done!`.

World/map points are transformed **once** into the arm frame. They are snapshots:
if the rover moves afterward, the retained arm-relative point does not continue
tracking the original stationary-world location. The completion log's original
frame/coordinates describe the accepted request; arrival is evaluated against
its converted arm-frame snapshot. Keep the rover stationary or design continuous
world-target tracking explicitly.

## 7. Cartesian tracking and FK trajectories

### The controller closes the loop

The Cartesian controller requires targets already in its configured base frame.
It rejects wrong-frame, non-finite, or unusable-quaternion inputs and normalizes
valid quaternions. A real-time buffer transfers accepted commands from the ROS
callback to the update loop.

On each update it synchronizes the internal model with measured joint positions,
computes translation and rotation error, applies Cartesian PD control, and uses
the configured solver to turn that error into joint commands. The default base
solver is `forward_dynamics`. Rover configuration sets **10 internal iterations**
with **0.02 s internal steps**. These are numerical solver steps, not 200 ms of
wall-clock time or a hardware controller frequency.

Conceptually the per-axis feedback is:

```text
control input = error_scale * (P * pose_error + D * change_in_error / internal_dt)
```

The controller's internal error clamps and solver joint limits do not constitute
a workspace/collision planner. Five independent arm joints generally cannot
satisfy arbitrary six-dimensional position-plus-orientation goals. A Cartesian
controller can compromise or stall even though its input message is valid.
Inspect translation and rotation errors separately before increasing gains.

### Why IK streams but FK publishes once per command

The Cartesian controller tracks an ongoing target stream and has a watchdog.
FK sends a finite-duration trajectory only when its target changes or is seeded:
the default is **0.2 s**, ending with zero velocities. Republishing that same
trajectory each timer tick would repeatedly move its endpoint into the future.

Both modes currently use discrete key increments. Operating-system key-repeat
rate therefore influences target speed. Jogging can also accumulate a desired
pose far ahead of measured motion; there is no general measured-to-target leash
or velocity-command jog policy. Address those policies explicitly if designing
continuous teleoperation rather than assuming PD gains solve input windup.

### Home remains deliberately bounded

IK home requests `[0, 0, 0.3]` m in the arm base with identity orientation. It is
rejected if translation exceeds **0.25 m** or rotation exceeds **0.5 rad** from
the measured pose. FK home requests joint zeros clipped to URDF limits, with
per-joint jump limits of **0.025 m** for joint1 and **0.25 rad** for the others.
These are home-jump guards, not reachability proofs. Jog closer instead of
silently raising a home cap to compensate for a frame/model mistake.

## 8. Trace a coordinated grasp

`grasp x y z [frame]` takes a different path from ordinary point entry. The
keyboard sends `/grasp/point`; it does not first publish that point as its own
Cartesian move. `Grasp point sent` confirms a request was published, not that
planning or ownership succeeded.

```mermaid
sequenceDiagram
    participant K as Keyboard
    participant G as Grasp coordinator
    participant C as Cartesian controller
    participant F as Gripper controller
    K->>G: PointStamped grasp request
    G->>G: Validate feedback/frames; plan approach and grasp
    G->>K: SetBool true: acquire ownership
    K-->>G: Lease granted; keyboard target stream suspended
    G->>F: Open to configured width
    loop Approach waypoints and ownership renewal
        G->>C: PoseStamped arm target
        G->>G: Check measured pose and settling
        G->>K: Renew lease
    end
    G->>F: Close gradually; inspect bilateral contact
    G->>G: Success / failure / cancellation
    G->>C: Hold measured arm pose when available
    G->>F: Hold measured opening when available
    G->>K: SetBool false: release ownership
    K->>K: Re-seed from measured state
```

### Planning checks a pose sequence

The coordinator converts a point request to a pose using the current **measured**
tool orientation. `/grasp/target` instead supplies an explicit orientation. Target
poses are anchored in `fixed_frame` (`world` by default); nonzero request stamps
must be recent, while a zero timestamp requests the latest transform.

The default pre-grasp is **5 cm behind the goal along tool +Z**. Five approach
segments produce six checked poses, from pre-grasp through the final goal.
URDF-based bounded least squares checks position and orientation errors within
joint limits, using measured and mid-limit seeds. This is a feasibility estimate,
not the same iterative tracking loop used by the live Cartesian controller.

If a rover translation could make the pose sequence feasible, a bounded planar
search reports `move <x, y, 0>` in `base_link`. Default sampling is 0.1 m radius
steps, up to 1 m, with eight directions. The coordinate sign describes rover
motion, not another arm target. The code does **not** command locomotion.
The estimate is the first feasible sampled translation, not a global optimum;
no result can prove that all other configurations are unreachable. Planning has
a 15 s cooperative budget and does not check obstacles, self-collision, terrain,
or rover stability.

Planning runs on a worker thread so the ROS executor can continue receiving
feedback and cancellation. Do not move numerical search into a timer callback
without a bounded execution/cancellation strategy.

### Execution has stronger arrival criteria than point mode

After ownership is granted, the coordinator opens to **0.07 m** and progresses
through `opening -> approaching -> closing`. Each waypoint must meet position
(**5 mm**) and orientation (**0.05 rad**) tolerances, plus estimated tool speed
limits, continuously for **0.5 s**. Stage timeout is **20 s**, reset when advancing
to the next approach waypoint/stage.

The arm must remain at the grasp pose while closing. The rover anchor is checked;
rover translation/rotation beyond the configured position/orientation tolerances
fails the sequence and asks for a new fixed-frame request. This is not active
compensation for rover movement.

The coordinator commands a symmetric opening decrease at **0.005 m/s** using
its 50 ms sequence steps. Contact on either side stops further narrowing while
contact settles. After **0.3 s** of a stable contact pattern, bilateral measured
forces at least **1 N** per side mean success; one-sided contact means failure.
Contact loss while settling also fails. Full closure without contact is not
success. A bilateral-contact result only confirms this contact criterion: the
sequence does not lift the object, verify retention, identify the held object,
or prove that the contact is with the intended object.

### Ownership is cooperative

The keyboard grants ownership only when IK and fresh feedback are ready. The
lease defaults to **3 s** and the coordinator schedules renewals about every
**0.4 s**. Ownership acknowledgement timeout is **1 s**. `M` during a grasp asks
for cancellation before proceeding to FK. Normal completion/cancellation holds
measured arm/gripper state when available, releases ownership, then re-seeds
keyboard targets.

This lease mitigates a crashed coordinator; it is not a controller-enforced
fencing token. Other publishers can still write to the same target topics.
A stalled/late publisher and lease expiry are not equivalent to a formally
exclusive hardware command channel. Use one command source and verify ownership
before diagnosing a target that appears to change by itself.

## 9. Contact telemetry, the temporary bypass, and grip confidence

The feedback adapter obtains finger position/velocity from gripper controller
state, then multiplies by two to report full opening width/speed. For contacts,
it matches finger collision names, projects each wrench onto its contact normal,
and sums absolute normal force. Wrench and normal must share a coordinate frame.

Pressure is nominal force divided by the configured finger-face area:
`0.02 * 0.06 = 0.0012 m²`. Combined pressure is `(left_force + right_force) /
(2 * area)`. It is not measured local pressure or a contact-area estimate.
This area is currently hardcoded and must be revisited when finger geometry
changes.

Fortress requires the world's Contact system and the correct per-sensor
`contact/topic` setting. URDF-to-SDF conversion appends `_collision`, so the
adapter expects names such as `left_finger_collision_collision`. Wrong names can
silently exclude genuine contacts. A working sensor can also be silent until
contact actually occurs: this is an event stream, not a reliable zero-force
heartbeat.

Telemetry reports NaN when no force sample has arrived, when data are invalid,
or when the last contact is older than **0.25 s** in ROS time. NaN means
**unknown**, not zero. Fresh width/speed can coexist with unknown forces.

The temporary default is `require_contact_feedback: false`. It allows opening,
approach, and slow closure when force readings are unavailable; it does **not**
disable fresh joint/gripper-motion checks, controller checks, URDF limits,
settling checks, or the bilateral-contact requirement for success. Unknown
forces are not replaced with fabricated zeros. Fully closing with missing force
feedback reports `failed: gripper closed; contact feedback unavailable`.

Set that parameter to true to restore strict contact readiness. With Fortress's
event-only behavior, doing so can recreate the startup catch-22: a request is
rejected before moving because contact has not happened yet. A robust permanent
design needs a way to distinguish a healthy no-contact sensor from a disconnected
path, rather than inferring health solely from force event age.

## 10. Time, watchdogs, and failure boundaries

| Mechanism | Clock / effect | What it does not establish |
| --- | --- | --- |
| Dynamic TF/request freshness | ROS time, normally `/clock` in simulation | A frame name existing does not make its timestamp usable. |
| Keyboard joint receive age | Monotonic elapsed time, default 1 s | A recent packet can still contain an out-of-limit joint. |
| Grasp checks | Both receive age and ROS header freshness | Contact readiness bypass does not bypass stale width/position feedback. |
| Grasp planning/lease/stage timing | Monotonic elapsed time | Simulation pauses can consume elapsed budgets; ROS timers may only observe the expiry after resuming. |
| Cartesian command watchdog | Steady clock since valid command reception, default 0.5 s | Requires controller manager/update loop to remain running; it is not a motor-driver communication watchdog. |

If joint feedback goes stale during IK, the keyboard stops publishing, discards
its pending arrival notification, and waits to re-seed from fresh state. The
Cartesian watchdog then latches measured joint positions and commands zero
velocity when the stream expires. A stopped keyboard does not keep asking the
controller to chase its old Cartesian goal forever.

The controller watchdog measures command **receipt age**, not the age of a
physical observation or the target header timestamp. Repeatedly replaying an old
but otherwise valid pose keeps that watchdog alive. Observation freshness and
intent cancellation belong to the upstream command policy.

Only about `1e-8` m/rad of joint-limit numerical roundoff is tolerated in feedback.
This does not widen command limits; FK seeds are clipped to exact limits. Larger
overshoot blocks commands, including normal keyboard attempts to recover it.
Investigate simulation/controller state rather than enlarging URDF bounds to
hide it.

Holding a position is not removing power, proving a collision-free state, or
handling a dead controller manager. Real hardware needs a defined timeout and
halt/hold policy in its own communication/control layer. Validate that interface
against the actual joint names, units, and command modes before treating the
simulation as a deployment guarantee.

## 11. Debug from the rejected boundary outward

| Symptom or message | Inspect first | Reason / useful next decision |
| --- | --- | --- |
| `Arm not ready` | Active controllers, `/robot_description`, every joint's receive age/limits, `arm_base_link <- tool0` TF | Startup deliberately waits instead of moving to a stale/default target. |
| No active IK or FK / switch remains pending | `list_controllers`, `switch_controller`, controller manager logs | Changing UI mode alone cannot grant joint interfaces; a lost service response can wedge the current client. |
| `map`/`world` frame missing | Which localization source actually publishes TF; arm-only TF option; SLAM state | Ground-truth odometry is not an implicit world/map TF connection. |
| “stale or in the future” | Node `use_sim_time`, `/clock`, joint/TF stamps and TF history | A large clock mismatch is not solved by increasing a small freshness tolerance. |
| `IK sent` but no motion | Controller state, base-frame spelling, target stream rate, actual target versus measured tool pose | The log proves publication only. An inactive controller ignores targets. |
| Moving but never `Done!` | Measured position error, requested orientation, limits, TF freshness | Ordinary points lack a reachability precheck; the five-joint arm may not realize the requested pose. |
| `Done!` while still moving slightly | Position tolerance and measured velocity | Completion currently has no dwell/velocity requirement. Use grasp settling logic as a model if stronger point completion is needed. |
| `Grasp point sent` followed by rejection | `/grasp/status`, named readiness problem, active IK/gripper controllers | A subscriber existing is not a readiness acknowledgement. |
| “planning failed” / reposition suggestion | Goal frame/orientation, URDF chain, planning budget, approach poses | A point can be reachable while its required orientation or pre-grasp is infeasible. A timeout is inconclusive. |
| Force NaN but width valid | Contact plugin, sensor topics/collision names, bridge, event age | Contact absence and telemetry loss are different from missing gripper joint feedback. |
| One-sided contact / empty closure | Object position relative to finger faces, alignment, force threshold and real sensor values | A geometrically reached tool pose does not establish an object is inside the jaws. |
| Arm target changes unexpectedly | Number of topic publishers, grasp lease state, another RViz/legacy/Xbox client | Cooperative ownership cannot prevent arbitrary external publishers from competing. |
| Home rejected | Measured-to-home translation/rotation/joint differences | Home guards are independent of the removed ordinary-point distance cap. |

Read-only probes for those questions:

```bash
ros2 control list_controllers
ros2 node info /keyboard_arm_controller
ros2 topic echo /joint_states --once
ros2 topic info -v /cartesian_motion_controller/target_frame
ros2 topic hz /cartesian_motion_controller/target_frame
ros2 topic echo /gripper/telemetry --once
ros2 topic echo /grasp/status --qos-durability transient_local --once
ros2 param get /keyboard_arm_controller use_sim_time
ros2 param get /grasp_coordinator require_contact_feedback
ros2 run tf2_ros tf2_echo arm_base_link tool0 --ros-args -p use_sim_time:=true
```

Compare target and measurement in the **same frame and time basis**. Seeing a
rover world position near the requested point does not show that the tool is
near it. A single successful `tf2_echo` shows a current transform, not continuous
feedback health or the historical transform needed by a camera observation.

## 12. Where design changes belong

| Desired change | Correct layer and reasoning |
| --- | --- |
| Key layout, point-entry prompts, arrival message | Keyboard UI and acceptance/completion policy; do not modify IK to fix a terminal issue. |
| Continuous joystick speed / target windup control | Operator command policy, including measured-state limits and rate/duration semantics. |
| Tracking responsiveness | Cartesian gains/solver configuration, after frames and goal feasibility are correct. Profile iteration count rather than assuming more is always better. |
| Finger geometry or asymmetric jaws | URDF plus width/telemetry conversion; `width = 2q` is a model assumption, not a universal gripper law. |
| Grasp approach direction or settling | Coordinator goal construction and sequence criteria. |
| Numerical reachability/repositioning | `arm_reachability.py`; distinguish a feasible pose from a collision-free trajectory. |
| Guaranteed single-writer ownership | Arbitration at the controller/command boundary; a UI lease alone is advisory. |
| Camera-based autonomous grasping | A separate selection, association, grasp-pose, freshness, and request/result contract upstream of the coordinator. YOLO's bare point output is insufficient. |
| Real-robot communication loss | Hardware/firmware timeout and halt/hold behavior; the Python timer cannot enforce it after its process or network disappears. |

Primary source entry points:

- [Keyboard node](src/cartesian_motion_controller/scripts/keyboard_arm_control.py),
  [manual gripper component](src/cartesian_motion_controller/scripts/manual_gripper_control.py),
  and [grasp coordinator](src/cartesian_motion_controller/scripts/grasp_coordinator.py).
- [URDF kinematics/reachability](src/cartesian_motion_controller/scripts/arm_reachability.py).
- [Cartesian controller](src/cartesian_motion_controller/src/cartesian_motion_controller.cpp)
  and [controller base](src/cartesian_controller_base/src/cartesian_controller_base.cpp).
- [Gripper telemetry](src/cartesian_controller_simulation/scripts/gripper_telemetry.py),
  [arm geometry](src/cartesian_controller_simulation/urdf/arm_updated.urdf.xacro),
  [rover simulation composition](../urc_bringup/launch/sim.launch.py).
- [Keyboard tests](src/cartesian_motion_controller/test/test_arm_keyboard_control.py),
  [terminal tests](src/cartesian_motion_controller/test/test_keyboard_terminal.py),
  [grasp tests](src/cartesian_motion_controller/test/test_grasp.py), and
  [controller watchdog test](src/cartesian_motion_controller/test/test_command_timeout.cpp).

Before changing behavior, capture the rejected request, chosen frames, active
controllers, target stream, measured tool pose, and gripper telemetry. Test one
boundary at a time. The existing tests cover parsing, readiness, ownership,
point completion, contact outcomes, and timeout behavior; they do not replace a
simulation or physical trial of a changed grasp geometry or controller tuning.
