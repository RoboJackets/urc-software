#include "urc_path_planning/smoothing_pipeline.hpp"

#include <cmath>
#include <stdexcept>
#include <utility>

#include "urc_path_planning/path_costmap.hpp"

namespace urc_path_planning
{
void SmoothingSettings::validate() const
{
  if (!std::isfinite(optimization.data_weight) || optimization.data_weight < 0.0 ||
    !std::isfinite(optimization.smoothness_weight) || optimization.smoothness_weight < 0.0 ||
    !std::isfinite(optimization.obstacle_weight) || optimization.obstacle_weight < 0.0 ||
    !std::isfinite(optimization.tolerance) || optimization.tolerance <= 0.0 ||
    !std::isfinite(optimization.maximum_step) || optimization.maximum_step <= 0.0 ||
    optimization.maximum_iterations == 0 || !std::isfinite(sampling.sample_spacing) ||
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
  const GradientDescentSmoother optimizer(settings_.optimization);
  const BSplineSmoother sampler(settings_.sampling);
  // One control per A* pose retains route-index correspondence. Reducing controls
  // requires a separate fit and new correspondence, not dropping grid waypoints.
  const BSplineCurve curve(
    original, costmap.resolution() / 2.0, settings_.curve_type, settings_.sampling.maximum_samples);
  const auto controls = optimizer.optimizeControls(original, curve, costmap);
  auto candidate = sampler.samplePath(controls, settings_.curve_type);
  if (costmap.isPathAcceptable(candidate, original)) {
    return {std::move(candidate), SmoothingOutcome::Optimized, {}};
  }
  const SplineRepair repairer({
      settings_.optimization, settings_.sampling, settings_.curve_type,
      settings_.repair_iterations});
  auto repaired = repairer.repair(original, controls, costmap);
  if (repaired) {
    return {std::move(*repaired), SmoothingOutcome::Repaired, {}};
  }
  return {original, SmoothingOutcome::Original, "Validation/repair could not meet A* risk limits"};
}
}  // namespace urc_path_planning
