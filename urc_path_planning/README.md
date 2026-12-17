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

After A* completes, the planner samples a clamped cubic B-spline whose control
points are the original A* poses. The B-spline alone does the smoothing: it rounds
A*'s grid corners and is resampled every `smoothing.bspline.sample_spacing` meters.
`smoothing.bspline.enabled: false` publishes the A* polyline instead.

The sampled path is checked against the same costmap snapshot A* searched. Each
segment is walked cell by cell, including both side cells at exact diagonal corner
crossings. The path is accepted only if it enters no lethal or off-map cell and its
maximum cost and distance-weighted average cost are no worse than the original A*
path's. Accepted B-splines are published unchanged.

If the check fails, a bounded local repair moves only the control points that shape
the rejected segments; all other controls and both endpoints stay fixed. Repair
minimizes, over those segments only:

- distance from the corresponding A* route positions (`smoothing.repair.data_weight`)
- cost above the segment's limit: A*'s maximum or average cost, and strictly below
  `lethal_cost` for collisions (`smoothing.repair.obstacle_weight`, in m²)
- bending of the moved controls (`smoothing.repair.smoothness_weight`), which
  prevents kinks without smoothing accepted segments

Each step moves a control at most `smoothing.repair.maximum_step` meters and is
rescored on the resampled output. A repaired path must pass the full check above.
If repair is disabled (`smoothing.repair.maximum_iterations: 0`), exhausts its
iterations, stalls, or exceeds `smoothing.maximum_samples`, the service and `/path`
return the untouched original A* path. Logs distinguish B-spline acceptance,
repair, and fallback.

## Design decisions and remaining limits

- No optimizer adjusts segments that pass the check. Smoothing is entirely the
  B-spline's; repair only corrects segments that are unsafe or riskier than A*.
- One control per A* pose is kept to preserve route correspondence. With controls
  one cell apart, the B-spline rounds corners over only a few cells.
- Acceptance uses maximum and distance-weighted average cost. A shorter path may be
  rejected even when its total exposure (`average * length`) decreases.
- Flat cost regions have zero cost gradient; repair relies on the route pull there
  and can fail, which returns the A* path.
- Planning is position-only: endpoint headings and hard curvature limits are not
  enforced. Footprint clearance comes from the costmap layer's inflation.
- The checks cover the published polyline at plan time, not later map changes.
- A* itself checks only the destination cell of a diagonal move and does not reject
  a lethal start. Fallback paths keep those limits.
- `smoothPlan` is the recovery boundary: any smoothing error returns the original
  A* path with a logged reason; A* failures return `GeneratePlan::FAILURE`.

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
