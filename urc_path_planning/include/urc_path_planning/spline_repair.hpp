#ifndef URC_PATH_PLANNING__SPLINE_REPAIR_HPP_
#define URC_PATH_PLANNING__SPLINE_REPAIR_HPP_

#include <cstddef>
#include <optional>

#include <nav_msgs/msg/path.hpp>

#include "urc_path_planning/bspline_curve.hpp"
#include "urc_path_planning/bspline_smoother.hpp"

namespace urc_path_planning
{
class PathCostmap;

// Weights apply only to curve samples on rejected segments.
struct RepairWeights
{
  double data_weight = 0.5;
  // Keeps repaired controls from kinking; the B-spline itself supplies smoothing.
  double smoothness_weight = 0.1;
  double obstacle_weight = 0.1;
  // Maximum control displacement per step, in meters.
  double maximum_step = 0.05;
};

struct SplineRepairParameters
{
  RepairWeights weights;
  BSplineParameters sampling;
  CurveType curve_type = CurveType::Cubic;
  std::size_t maximum_iterations = 50;
};

class SplineRepair
{
public:
  // Parameters are validated by SmoothingSettings at the pipeline boundary.
  explicit SplineRepair(SplineRepairParameters parameters);

  // Starts from the B-spline whose controls are the original A* poses and moves
  // only controls that shape rejected segments; endpoints never move.
  // Returns only a fully validated, risk-compared path. Zero iterations disables repair.
  std::optional<nav_msgs::msg::Path> repair(
    const nav_msgs::msg::Path & original_path, const PathCostmap & costmap) const;

private:
  SplineRepairParameters parameters_;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__SPLINE_REPAIR_HPP_
