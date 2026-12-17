#include "urc_path_planning/smoothing_pipeline.hpp"

#include <cmath>
#include <stdexcept>
#include <utility>

#include "urc_path_planning/path_costmap.hpp"

namespace urc_path_planning
{
void SmoothingSettings::validate() const
{
  const auto & weights = repair_weights;
  if (!std::isfinite(weights.data_weight) || weights.data_weight < 0.0 ||
    !std::isfinite(weights.smoothness_weight) || weights.smoothness_weight < 0.0 ||
    !std::isfinite(weights.obstacle_weight) || weights.obstacle_weight < 0.0 ||
    !std::isfinite(weights.maximum_step) || weights.maximum_step <= 0.0 ||
    !std::isfinite(sampling.sample_spacing) ||
    sampling.sample_spacing <= 0.0 || sampling.maximum_samples < 2 ||
    (curve_type != CurveType::Cubic && curve_type != CurveType::Polyline))
  {
    throw std::invalid_argument("Invalid smoothing settings");
  }
}

SmoothingPipeline::SmoothingPipeline(SmoothingSettings settings)
: settings_(settings)
{
  settings_.validate();
}

SmoothingResult SmoothingPipeline::run(
  const nav_msgs::msg::Path & original, const PathCostmap & costmap) const
{
  // One control per A* pose retains route-index correspondence. Reducing controls
  // requires a separate fit and new correspondence, not dropping grid waypoints.
  auto candidate = BSplineSmoother(settings_.sampling).samplePath(original, settings_.curve_type);
  if (costmap.isPathAcceptable(candidate, original)) {
    return {std::move(candidate), SmoothingOutcome::Smoothed, {}};
  }
  const SplineRepair repairer({
      settings_.repair_weights, settings_.sampling, settings_.curve_type,
      settings_.repair_iterations});
  auto repaired = repairer.repair(original, costmap);
  if (repaired) {
    return {std::move(*repaired), SmoothingOutcome::Repaired, {}};
  }
  return {original, SmoothingOutcome::Original, "Validation/repair could not meet A* risk limits"};
}
}  // namespace urc_path_planning
