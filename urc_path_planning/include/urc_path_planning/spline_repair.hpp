#ifndef URC_PATH_PLANNING__SPLINE_REPAIR_HPP_
#define URC_PATH_PLANNING__SPLINE_REPAIR_HPP_

#include <cstddef>
#include <optional>

#include <nav_msgs/msg/path.hpp>

#include "urc_path_planning/bspline_curve.hpp"
#include "urc_path_planning/bspline_smoother.hpp"
#include "urc_path_planning/gradient_descent_smoother.hpp"

namespace urc_path_planning
{
class PathCostmap;

struct SplineRepairParameters
{
  SmoothingParameters smoothing;
  BSplineParameters sampling;
  CurveType curve_type = CurveType::Cubic;
  std::size_t maximum_iterations = 50;
};

class SplineRepair
{
public:
  // Parameters are validated by SmoothingSettings at the pipeline boundary.
  explicit SplineRepair(SplineRepairParameters parameters);

  // Controls retain the original endpoint poses; all descent steps preserve them.
  // Returns only a fully validated, risk-compared path. Zero iterations disables repair.
  std::optional<nav_msgs::msg::Path> repair(
    const nav_msgs::msg::Path & original_path, const nav_msgs::msg::Path & controls,
    const PathCostmap & costmap) const;

private:
  SplineRepairParameters parameters_;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__SPLINE_REPAIR_HPP_
