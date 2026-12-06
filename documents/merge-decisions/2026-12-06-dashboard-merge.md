# Dashboard pull: quick merge decisions — 2026-12-06

Request: resolve and document this pull quickly, with fewer tests. Continue
favoring master's navigation changes while keeping the arm simulation usable.

- Ours: `7e2f468124f6cf35e3a27ba754fc6498e7e64228`.
- Incoming: `0bfc3725b878a256fe6b1ab61895949701b63bb4`
  (`Feat/dashboard bridge (#352)`).
- Merge base: `d040d1831c12b5d54a52efc528c4c03507f0ea62`.
- Six conflicted paths; this pull is not limited to launch changes. It also
  contains broad formatting/line-ending churn, gesture recognition/model/action
  additions, ArUco changes, and navigation updates. Clean incoming changes are
  retained, except the integration blockers listed below. This is not a full
  audit of every incoming file.
- Resolutions are staged; no merge commit is created. Existing untracked logs
  from earlier merges are left untouched.

## Conflict choices

| File | Decision and reason |
| --- | --- |
| `urc_bringup/launch/sim.launch.py` | Keep the working combined arm launch: arm/camera model, scaling, IK/FK/gripper controllers, coordinator, telemetry, monitoring, resource-path append, and success-checked startup. Retain incoming ArUco frame/convention parameters (`base_link`, `map`, zero center offset, `auto` camera convention). Do not import duplicate argument/node/environment definitions, bare-rover regression, fixed controller timers, forced display, or forced UDP-only DDS transport. Ground-truth TF still defaults off for SLAM ownership. |
| `urc_bringup/config/test_controllers.yaml` | Keep ours' arm/gripper definitions, gains and watchdog. A recursive YAML comparison verifies every incoming drive/rocker controller setting is preserved; incoming mostly removes arm entries and changes line endings. |
| `urc_controllers/src/rocker_tf_broadcaster.cpp` | Keep ours' configurable topic, per-message joint-name lookup, finite/bounds validation, and one publisher/parameter declaration. Incoming contains duplicated declarations and malformed nested logging, not a usable navigation improvement. |
| `urc_hw_description/world/marsyard2020.sdf` | Keep ours' Contact/Sensors setup and established invisible ground/friction. The actual conflict is whitespace; do not change simulation physics to resolve it. |
| `urc_bringup/README.md` | Retain both incoming dashboard/rosbridge instructions and existing performance-monitoring documentation, placing dashboard text before the monitoring subsection. |
| `urc_perception/README.md` | Use incoming broader package description and preserve new gesture-recognition documentation; keep the existing link to the YOLO engineering guide. |

## Additional integration blockers fixed

These were automatically merged without conflicts but would still break bringup:

1. **`urc_bringup/CMakeLists.txt`:** restore the existing valid package composition.
   Incoming adds a library referencing nonexistent `src/heartbeat_publisher.cpp`,
   `src/rocker_effort_pid.cpp`, and `src/rocker_tf_broadcaster.cpp`, plus component
   registrations for those absent implementations. Existing heartbeat/rocker
   components belong to `urc_platform`/`urc_controllers`; ground truth belongs to
   `urc_localization`. Keep model/RViz/monitor/ArUco installation and tests.
   The incoming `urc_bringup/src/ground_truth.cpp` remains as an unactivated
   incoming file; it has no matching local header and is not added to the build.
   Runtime continues using the existing localization implementation.
2. **Rocker header:** restore
   `urc_controllers/include/urc_controllers/rocker_tf_broadcaster.hpp` to match the
   selected implementation. The mixed header declared `invert_sign_` twice;
   incoming also introduced unused TF/bias/index state. No new rocker TF source
   or calibration behavior is enabled.
3. **Rover camera model:** retain the existing
   `urc_hw_description/urdf/simplified_swerve/simplified_swerve_sensors.xacro`.
   Incoming adds another camera/link/joint tree and an unmatched `</sensor>`
   closing tag. Keep the single RGB-D camera so existing depth localization works.
4. **Camera bridge:** remove the duplicate RGB-only bridge block in
   `urc_bringup/config/sim_config.yaml`. Keep Gazebo `/camera/image` to ROS
   `/camera/image_raw`, one `/camera/camera_info` entry, and the depth stream.
   Existing contact/clock/lidar/pose bridges remain.

Dashboard options in `autonomy_demo.launch.py`, new gesture-recognition code,
interfaces/model assets, and clean navigation changes are retained. No new arm
visual-servo, approach/restart, or pickup-verification feature is implemented by
this merge.

## Quick validation actually performed

- Python syntax checks for simulation and autonomy-demo launch files.
- XML/YAML parsing and recursive comparison of incoming drive-controller values.
- Loaded rover/grasp/spiral-search/SLAM descriptions, checked startup success and
  failure paths, and verified ground-truth TF stays off by default.
- Expanded three rover models and checked connected frame trees and unique
  names; verified one camera bridge per topic, Contact/Sensors plugins, and the
  existing ground-plane settings.
- Targeted C++ `-fsyntax-only` compilation of the resolved rocker source using
  existing package compile flags passed. No full package rebuild was performed.
- Working-tree and resolved-path staged diff checks passed; conflict-marker and
  unmerged-index scans passed after staging.
- Full staged `git diff --cached --check` still reports incoming CRLF/trailing-
  whitespace churn in unrelated files. That broad formatting cleanup is left
  untouched to keep this task quick and scoped.
- No full Python test suite, rover simulation, hardware trial, gesture-model
  inference, or navigation performance evaluation was run.

## Upstream CI markers found in final scan

`.github/workflows/ci.yml` arrived with literal conflict markers already committed
in the incoming revision, so Git did not list it as unmerged. Keep its newer
`origin/master` side (lint/build/ci-success jobs, modern checkout, concurrency,
and read-only permissions), discard the obsolete competing workflow, and parse
its YAML. CI itself was not executed. Its whitespace check may still reject the
unrelated incoming line-ending churn noted above.

## Review or revise

```bash
git show 7e2f468:urc_bringup/launch/sim.launch.py
git show 0bfc372:urc_bringup/launch/sim.launch.py
git diff 0bfc372 -- urc_bringup/CMakeLists.txt
git diff --cached
```

Use the same commit references with any path above. Review individual blocks
rather than replacing the merged launch wholesale and dropping the arm features.
