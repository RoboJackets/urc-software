#include "urc_path_planning/spline_objective.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>

#include "urc_path_planning/bspline_curve.hpp"
#include "urc_path_planning/path_costmap.hpp"
#include "spline_penalties.hpp"

namespace urc_path_planning
{
SplineObjective::SplineObjective(
  const nav_msgs::msg::Path & anchor, const BSplineCurve & curve,
  const PathCostmap & costmap, SmoothingParameters parameters)
: anchor_(anchor), curve_(curve), costmap_(costmap), parameters_(parameters)
{
}

void SplineObjective::addCurveCosts(
  const nav_msgs::msg::Path & controls, ObjectiveEvaluation & result) const
{
  if (curve_.samples().empty()) {
    return;
  }
  // Risk is sampled on the curve, then differentiated back through its basis.
  const double weight = parameters_.obstacle_weight / curve_.samples().size();
  const double anchor_weight = parameters_.data_weight / curve_.samples().size();
  for (const auto & sample : curve_.samples()) {
    const auto position = curve_.evaluate(sample, controls);
    const auto anchor = routeAnchor(sample, anchor_);
    const double dx = position.x - anchor.x;
    const double dy = position.y - anchor.y;
    double cost;
    geometry_msgs::msg::Point spatial_gradient;
    if (!costmap_.sampleCost(position, cost, spatial_gradient)) {
      result.cost = std::numeric_limits<double>::infinity();
      return;
    }
    result.cost += 0.5 * (weight * cost * cost + anchor_weight * (dx * dx + dy * dy));
    for (std::size_t index = 0; index < sample.count; ++index) {
      auto & gradient = result.gradient[sample.indices[index]];
      gradient.x += sample.weights[index] *
        (anchor_weight * dx + weight * cost * spatial_gradient.x);
      gradient.y += sample.weights[index] *
        (anchor_weight * dy + weight * cost * spatial_gradient.y);
    }
  }
}

ObjectiveEvaluation SplineObjective::evaluate(const nav_msgs::msg::Path & controls) const
{
  if (controls.poses.size() != anchor_.poses.size()) {
    throw std::invalid_argument("Spline controls must retain the A* anchor correspondence");
  }
  ObjectiveEvaluation result;
  result.gradient.resize(controls.poses.size());
  if (controls.poses.empty()) {
    return result;
  }
  addBendingPenalty(controls, parameters_.smoothness_weight / controls.poses.size(), result);
  addCurveCosts(controls, result);
  result.gradient.front() = geometry_msgs::msg::Point{};
  result.gradient.back() = geometry_msgs::msg::Point{};
  return result;
}
}  // namespace urc_path_planning
