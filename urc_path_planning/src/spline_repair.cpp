#include "urc_path_planning/spline_repair.hpp"

#include <algorithm>
#include <cmath>
#include <utility>

#include "spline_repair_objective.hpp"
#include "control_descent.hpp"

namespace urc_path_planning
{
namespace
{
constexpr std::size_t kBacktracksPerDirection = 6;

struct RepairState
{
  nav_msgs::msg::Path controls;
  nav_msgs::msg::Path path;
  PathRisk risk;
  PathRisk violations;
  bool traversable = false;
};

std::optional<RepairState> assess(
  nav_msgs::msg::Path controls, const RepairContext & context)
{
  auto path = BSplineSmoother(context.parameters.sampling).samplePath(
    controls, context.parameters.curve_type);
  const auto risk = context.costmap.evaluateRisk(path);
  if (!risk) {
    return std::nullopt;
  }
  const auto & reference = context.reference_risk;
  const PathRisk violations{
    std::max(0.0, risk->maximum_cost - reference.maximum_cost),
    std::max(0.0, risk->distance_weighted_average_cost - reference.distance_weighted_average_cost)};
  return RepairState{
    std::move(controls), std::move(path), *risk, violations,
    context.costmap.isRiskTraversable(*risk)};
}

bool tryDirection(
  const RepairContext & context, const SplineRepairObjective & objective,
  RepairState & state, const ObjectiveEvaluation & direction, double full_cost)
{
  ControlDescent descent(state.controls, direction, context.parameters.smoothing.maximum_step);
  if (!descent.usable()) {return false;}
  for (std::size_t attempt = 0; attempt < kBacktracksPerDirection; ++attempt) {
    auto trial = assess(descent.trial(), context);
    if (trial && (!state.traversable || trial->traversable) &&
      trial->violations.isNoWorseThan(state.violations))
    {
      const auto trial_evaluation = objective.evaluate(trial->controls);
      const bool improves_constraints = (!state.traversable && trial->traversable) ||
        !state.violations.isNoWorseThan(trial->violations);
      const bool improves_surrogate =
        descent.sufficientlyDecreases(full_cost, trial_evaluation.cost);
      if (improves_constraints || improves_surrogate) {
        state = std::move(*trial);
        return true;
      }
    }
    descent.backtrack();
  }
  return false;
}

bool tryRepairStep(
  const RepairContext & context, const SplineRepairObjective & objective, RepairState & state)
{
  const auto full = objective.evaluate(state.controls);
  if (!std::isfinite(full.cost)) {return false;}
  if (tryDirection(context, objective, state, full, full.cost)) {return true;}
  // Bending may oppose escape. Try a feasibility direction, retaining the full
  // bending objective for plateau steps and exact constraints for every trial.
  const auto feasibility = objective.evaluateFeasibility(state.controls);
  return tryDirection(context, objective, state, feasibility, full.cost);
}
}  // namespace

SplineRepair::SplineRepair(SplineRepairParameters parameters)
: parameters_(parameters)
{
}

std::optional<nav_msgs::msg::Path> SplineRepair::repair(
  const nav_msgs::msg::Path & original_path, const nav_msgs::msg::Path & controls,
  const PathCostmap & costmap) const
{
  if (parameters_.maximum_iterations == 0 || original_path.poses.size() < 3 ||
    controls.poses.size() != original_path.poses.size())
  {
    return std::nullopt;
  }
  const auto reference = costmap.evaluateRisk(original_path);
  if (!reference) {
    return std::nullopt;
  }
  const RepairContext context{original_path, costmap, *reference, parameters_};
  auto state = assess(controls, context);
  if (!state) {
    return std::nullopt;
  }
  for (std::size_t iteration = 0; iteration < parameters_.maximum_iterations; ++iteration) {
    if (state->traversable && state->risk.isNoWorseThan(*reference)) {
      return std::move(state->path);
    }
    const SplineRepairObjective objective(context, state->controls, state->path, state->risk);
    if (!tryRepairStep(context, objective, *state)) {
      return std::nullopt;
    }
  }
  if (state->traversable && state->risk.isNoWorseThan(*reference)) {
    return std::move(state->path);
  }
  return std::nullopt;
}
}  // namespace urc_path_planning
