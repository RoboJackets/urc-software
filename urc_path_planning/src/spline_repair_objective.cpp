#include "spline_repair_objective.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

#include "spline_penalties.hpp"
#include "path_geometry.hpp"

namespace urc_path_planning
{
namespace
{
using Point = geometry_msgs::msg::Point;

std::vector<double> curveDistances(const BSplineCurve & curve, const nav_msgs::msg::Path & controls)
{
  std::vector<double> distances(curve.samples().size(), 0.0);
  for (std::size_t index = 1; index < distances.size(); ++index) {
    const auto a = curve.evaluate(curve.samples()[index - 1], controls);
    const auto b = curve.evaluate(curve.samples()[index], controls);
    distances[index] = distances[index - 1] + pointDistance(a, b);
  }
  return distances;
}

std::vector<double> outputDistances(
  const nav_msgs::msg::Path & path, const SplineRepairParameters & parameters, CurveType type)
{
  std::vector<double> distances(path.poses.size(), 0.0);
  const bool cubic = type == CurveType::Cubic;
  for (std::size_t index = 1; index < distances.size(); ++index) {
    const auto & a = path.poses[index - 1].pose.position;
    const auto & b = path.poses[index].pose.position;
    distances[index] = cubic ? index * parameters.sampling.sample_spacing :
      distances[index - 1] + pointDistance(a, b);
  }
  return distances;
}

struct RejectedSegment
{
  std::size_t index;
  double cost_limit;
};

std::vector<RejectedSegment> rejectedSegments(
  const RepairContext & context, const nav_msgs::msg::Path & path, const PathRisk & current_risk)
{
  std::vector<RejectedSegment> rejected;
  nav_msgs::msg::Path segment;
  segment.poses.resize(2);
  for (std::size_t index = 1; index < path.poses.size(); ++index) {
    segment.poses.front() = path.poses[index - 1];
    segment.poses.back() = path.poses[index];
    const auto risk = context.costmap.evaluateRisk(segment);
    const bool bad_average = risk && current_risk.distance_weighted_average_cost >
      context.reference_risk.distance_weighted_average_cost &&
      risk->distance_weighted_average_cost > context.reference_risk.distance_weighted_average_cost;
    if (risk && (bad_average || !context.costmap.isRiskTraversable(*risk) ||
      risk->maximum_cost > context.reference_risk.maximum_cost))
    {
      double limit = context.reference_risk.maximum_cost;
      if (!context.costmap.isRiskTraversable(*risk)) {
        limit = std::min(limit, context.costmap.maximumTraversableCost());
      }
      if (bad_average) {
        limit = std::min(limit, context.reference_risk.distance_weighted_average_cost);
      }
      rejected.push_back({index, limit});
    }
  }
  return rejected;
}

}  // namespace

SplineRepairObjective::SplineRepairObjective(
  const RepairContext & context, const nav_msgs::msg::Path & controls,
  const nav_msgs::msg::Path & sampled_path, const PathRisk & current_risk)
: context_(context), curve_(
    controls, context.parameters.sampling.sample_spacing,
    context.parameters.curve_type, context.parameters.sampling.maximum_samples)
{
  selectTargets(controls, sampled_path, current_risk);
}

void SplineRepairObjective::selectTargets(
  const nav_msgs::msg::Path & controls, const nav_msgs::msg::Path & sampled_path,
  const PathRisk & current_risk)
{
  const auto & context = context_;
  if (controls.poses.size() < 2 || sampled_path.poses.size() < 2) {
    return;
  }
  const auto distances = curveDistances(curve_, controls);
  auto output_distances = outputDistances(
    sampled_path, context.parameters,
    controls.poses.size() < 4 ? CurveType::Polyline : context.parameters.curve_type);
  output_distances.back() = distances.back();
  std::vector<double> limits(curve_.samples().size(), std::numeric_limits<double>::infinity());
  std::size_t first = 0;
  for (const auto & segment : rejectedSegments(context, sampled_path, current_risk)) {
    const auto index = segment.index;
    while (first + 1 < distances.size() && distances[first + 1] < output_distances[index - 1]) {
      ++first;
    }
    for (std::size_t sample = first; sample < distances.size(); ++sample) {
      limits[sample] = std::min(limits[sample], segment.cost_limit);
      if (distances[sample] >= output_distances[index]) {
        break;
      }
    }
  }
  active_controls_.assign(controls.poses.size(), false);
  for (std::size_t index = 0; index < limits.size(); ++index) {
    if (!std::isfinite(limits[index])) {continue;}
    const auto & sample = curve_.samples()[index];
    targets_.push_back({sample, limits[index]});
    for (std::size_t control = 0; control < sample.count; ++control) {
      active_controls_[sample.indices[control]] = true;
    }
  }
}

ObjectiveEvaluation SplineRepairObjective::evaluateFeasibility(
  const nav_msgs::msg::Path & controls) const
{
  ObjectiveEvaluation result;
  result.gradient.resize(controls.poses.size());
  const double count = std::max(std::size_t{1}, targets_.size());
  const double anchor_weight = context_.parameters.smoothing.data_weight / count;
  const double risk_weight = context_.parameters.smoothing.obstacle_weight / count;
  for (const auto & target : targets_) {
    const auto & sample = target.sample;
    const auto position = curve_.evaluate(sample, controls);
    const auto anchor = routeAnchor(sample, context_.anchor);
    double cost;
    Point spatial_gradient;
    if (!context_.costmap.sampleCost(position, cost, spatial_gradient)) {
      result.cost = std::numeric_limits<double>::infinity();
      return result;
    }
    const double excess = std::max(0.0, cost - target.cost_limit);
    const double dx = position.x - anchor.x;
    const double dy = position.y - anchor.y;
    result.cost += 0.5 * (anchor_weight * (dx * dx + dy * dy) + risk_weight * excess * excess);
    for (std::size_t index = 0; index < sample.count; ++index) {
      auto & gradient = result.gradient[sample.indices[index]];
      gradient.x += sample.weights[index] *
        (anchor_weight * dx + risk_weight * excess * spatial_gradient.x);
      gradient.y += sample.weights[index] *
        (anchor_weight * dy + risk_weight * excess * spatial_gradient.y);
    }
  }
  freezeInactive(result);
  return result;
}

ObjectiveEvaluation SplineRepairObjective::evaluate(const nav_msgs::msg::Path & controls) const
{
  auto result = evaluateFeasibility(controls);
  if (!controls.poses.empty() && std::isfinite(result.cost)) {
    addBendingPenalty(
      controls, context_.parameters.smoothing.smoothness_weight / controls.poses.size(), result);
  }
  freezeInactive(result);
  return result;
}

void SplineRepairObjective::freezeInactive(ObjectiveEvaluation & result) const
{
  // Neighboring bending terms matter, but unrelated controls remain constants.
  for (std::size_t index = 0; index < result.gradient.size(); ++index) {
    if (index == 0 || index + 1 == result.gradient.size() ||
      index >= active_controls_.size() || !active_controls_[index])
    {
      result.gradient[index] = geometry_msgs::msg::Point{};
    }
  }
}
}  // namespace urc_path_planning
