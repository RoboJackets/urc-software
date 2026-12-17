# URC Path Planning

`urc_path_planning` provides the rover's global A* planner and exposes it through
the `urc_msgs/srv/GeneratePlan` service.

## Planning versus following

These interfaces serve different parts of navigation:

| Interface | Responsibility |
| --- | --- |
| `GeneratePlan` service | Runs A* once and returns a waypoint path; it does not move the rover |
| `NavigateToWaypoint` action | Follows a supplied path, or requests an A* path for a goal and then follows it |

`NavigateToWaypoint` is implemented by `urc_trajectory_following`. The navigation
coordinator sends goal-based action requests, so the follower calls this
package's planning service before commanding motion.

## Planner server

`urc_path_planning_PlannerServer` is also registered as a composable ROS 2
component. Its parameters are in
[`config/planner_params.yaml`](config/planner_params.yaml). It uses these fixed
interfaces:

| Interface | Type | Purpose |
| --- | --- | --- |
| `/costmap` subscription | `grid_map_msgs/msg/GridMap` | Latest traversability map |
| `plan` service | `urc_msgs/srv/GeneratePlan` | Start and goal poses in; path and result code out |
| `/path` publisher | `nav_msgs/msg/Path` | Successful plans for visualization |

The planner reads the `costmap_layer` (default `traversability_inflated`) and
searches an eight-connected grid. Each move is weighted by its distance and the
destination cell's cost. Cells at or above `lethal_cost` are never entered.
Unobserved (NaN) cells cost `unknown_cost`, so known ground is preferred but
unseen ground is not forbidden.

After A* completes, the planner initializes a clamped cubic B-spline using the
original A* poses as control points, then optimizes those controls before sampling
the final path. `smoothing.bspline.enabled` selects cubic fitting; when disabled,
the same optimizer operates on the piecewise-linear control polygon. Paths with
fewer than four poses use the linear representation.

The objective combines three mean squared penalties: sampled curve displacement
from corresponding original A* polyline positions (`smoothing.data_weight`), control-polygon second differences
(`smoothing.smoothness_weight`), and cost sampled along the curve
(`smoothing.obstacle_weight`, in m²). Curve samples distribute their cost gradients
to the controls through the spline basis. Cost uses bilinear interpolation of cell
centers, substituting `unknown_cost` for NaN and clamping at map edges. Out-of-map
samples and infinite costs make the objective unavailable.

Endpoints and Z coordinates remain fixed. Each iteration proposes simultaneous
control updates, bounds displacement by `smoothing.maximum_step` meters, and
backtracks until the combined objective decreases sufficiently. An initially
unsafe spline can improve through unsafe intermediate states; these states are
never published. Optimization stops on small accepted movement, failed descent,
or `smoothing.maximum_iterations`. Both optimizers use curve-to-route anchoring;
weighted control-index progress defines correspondence, not nearest-point matching.

Objective sampling is fixed before optimization, using at least 20 samples per
cubic span and additional samples based on the original control lengths and half
the map resolution. Final sampling is rebuilt from the optimized controls and
resampled at `smoothing.bspline.sample_spacing` meters. `smoothing.maximum_samples`
bounds both sampling stages; exceeding it falls back to the original A* path.

Smoothing and final validation borrow A*'s converted costmap through a read-only
accessor, avoiding another map copy and conversion. The local A* instance owns the
map and outlives both operations; its map and selected layer remain unchanged.
The final candidate polyline is checked against that same map snapshot.
Validation walks crossed cells between poses, including both side
cells at exact diagonal corner crossings. Lethal cells, infinite costs, nonfinite
positions, empty paths, and out-of-map points reject the candidate. NaN cells remain
allowed through `unknown_cost`. Rejected candidates enter the bounded repair pass
described below before falling back to the untouched original A* path.

Final acceptance also compares the candidate with the original A* polyline using
raw cell costs on that same map: maximum cost and distance-weighted average cost,
`sum(cell_cost * distance_in_cell) / total_XY_distance`. Grid traversal integrates
actual cell-crossing lengths rather than averaging waypoint samples. In-map cells
touching corners, endpoints, or a segment along a cell boundary also contribute to
the maximum. Zero-distance touches have no weight in the average; along a boundary,
the average uses the native GridMap cell convention. Zero-length paths use their
point cost for the average. Neither metric may increase, apart from
floating-point roundoff in the average comparison. A higher maximum or average,
or unavailable risk for either path, prevents publication of that candidate.
NaN cells use the existing `unknown_cost`; no new risk margin is introduced.

`smoothing.repair.maximum_iterations` bounds a final local repair pass (50 by
default; zero disables it). Repair identifies output segments that violate maximum
risk, average risk, or collision constraints and maps their arc-length intervals to
the influencing spline controls. Only those controls can move; endpoints and Z
remain fixed. The localized objective uses the existing `data_weight` to pull curve
positions toward the corresponding original A* polyline positions, plus
`obstacle_weight` to penalize excess cost. Maximum-only failures target A*'s maximum;
average failures target A*'s average on contributing segments. Collision targets are
also capped strictly below `lethal_cost`. Overlapping targets use the stricter limit.
The same `smoothness_weight` second-difference penalty used by the main optimizer
penalizes bending across active controls and their neighbors, while unrelated
controls remain frozen. This discourages curvature spikes but is not a hard
curvature or turning-radius guarantee. The route pull can provide a direction in
flat cost regions without merely resetting the spline's controls.

Repair reuses `maximum_step` and `maximum_samples`, with at most 12 backtracking
trials per iteration: six with the full objective gradient, then up to six with a
risk/route direction if bending blocks progress. Both directions retain the full
bending objective for plateau steps; actual constraint improvement may outweigh
increased bending. Each trial is resampled and scored on the actual output
polyline. Neither positive maximum-risk excess nor average-risk excess may worsen;
a collision-free path cannot become colliding. A trial must reduce a constraint
violation or the localized objective. Remaining invalid intermediate paths are
never published. Every returned repair must pass both risk comparisons and all
collision checks. Unavailable map risk, fixed colliding endpoints, zero gradients,
failed descent, and exhausted iteration/sample budgets can still force fallback.
Repair retains the bending penalty while prioritizing the hard acceptance constraints.
The service and `/path` receive the untouched original A* path if repair cannot
produce an acceptable result; logs distinguish successful repair from fallback.

Optimization is local: flat cost regions can stall, and the weighted objective can
trade risk against smoothness and anchoring. The final comparison prevents worsening
the two aggregate risk metrics; it does not guarantee globally optimal clearance
or improvement at every location. Optimization samples risk, while final acceptance
checks cover the published polyline, not every point of the mathematical spline,
a separate footprint sweep, later map changes, or follower motion. The selected
layer's inflation supplies footprint clearance. Fallback retains A*'s existing
limits: diagonal side cells and lethal starts are not explicitly rejected, and
terrain beyond its out-of-map goal extension is unvalidated. Out-of-map goals
therefore fall back to the original path. A* search and its cost rules are unchanged.

## Design decisions and remaining limits

- Maximum and distance-weighted average cost remain the acceptance policy requested
  for this planner. Total exposure (`average * path length`) is a different metric:
  replacing the average could admit a shorter route through more dangerous terrain.
  A shorter path may therefore be rejected even when its total exposure decreases.
- One control per original A* waypoint is retained to preserve knot/index-progress
  correspondence and route fidelity. Reducing controls needs an explicit refit and
  new correspondence; dropping poses here would change the smoothing problem.
  Iteration and sample limits bound the current representation's work.
- Flat costs still have zero spatial gradient. Curve-to-route anchoring now helps
  both normal optimization and repair, but supplies no global escape guarantee.
  Samples below an applicable repair cost limit intentionally have no risk hinge
  penalty. Inventing a gradient would change the existing costmap meaning.
- A* and this postprocessor remain position-only. Start/goal positions are fixed;
  endpoint heading/tangents and hard curvature limits are not enforced. Those need
  a heading-constrained planning contract and rover turning limits. Cubic continuity
  and a bending penalty alone do not establish drivable curvature.
- Cubic mode defaults to true in code and YAML; false explicitly selects polyline
  optimization. It still uses a linear representation with fewer than four controls.
- The ROS `smoothPlan` method is the single recovery boundary after A* succeeds:
  smoothing configuration, setup, budget, and standard execution exceptions retain
  that original plan and report the reason. The standalone pipeline propagates
  errors to its caller. A* failures still
  return `GeneratePlan::FAILURE`. Allocation failure can prevent even constructing a
  fallback response; process-fatal errors are not recoverable by this boundary.
- Smoothing settings are validated once as they enter `SmoothingPipeline`. Signed
  ROS limit checks prevent conversion to huge unsigned counts; independent map
  geometry and public curve-allocation checks remain at their own boundaries.
  Direct optimizer/repair callers must supply settings satisfying
  `SmoothingSettings::validate()`. Traversal policy is validated by the owning
  planner before A* and borrowed read-only afterward.
- Optimizer and repair share control stepping, displacement bounds, and line-search
  calculations. They retain different acceptance policies and trial budgets. The
  sampler owns cubic/polyline dispatch; point geometry has one implementation.
- Repair assumes incoming controls retain A* endpoint poses and never updates them.
  It needs no endpoint reset or separate endpoint collision precheck. Final
  acceptance still rejects lethal endpoints, including lethal starts A* itself
  does not explicitly reject. The last-iteration acceptance check remains necessary.
- Settings and smoothing orchestration are separated from the ROS service callback.
  New implementation and private-header files must be included in the same commit
  as their CMake registrations; a build from an incomplete commit is unsupported.

## Usage

The normal entry point is the full autonomy stack:

```bash
ros2 launch urc_bringup autonomy.launch.py
```

To start only the planner server:

```bash
ros2 launch urc_path_planning planning.launch.py
```

The standalone launch requires a compatible `/costmap` publisher before plan
requests can succeed.

## Planning contract

- Request poses and the costmap must use `map` coordinates. The server does not
  transform request frames and publishes paths in `map`.
- The start must lie inside a valid costmap containing the
  `traversability_inflated` layer.
- When a goal lies outside the rolling costmap, A* plans to the map boundary and
  appends a straight segment to the requested goal. Terrain beyond the costmap
  is not validated.
- When the goal cell is lethal, A* ends at the first reachable traversable cell
  within `goal_snap_radius` of it (goals inside the costmap) or
  `boundary_snap_radius` (goals clipped to its boundary). For in-costmap goals
  that cell is the end of the path, so keep `goal_snap_radius` inside the
  coordinator's arrival radii. Each such plan logs a warning; a radius of 0
  rejects lethal goals.
- Invalid maps, out-of-bounds starts, and searches that reach neither the goal
  nor its snap radius return `GeneratePlan::FAILURE`.
