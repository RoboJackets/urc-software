#include "urc_path_planning/gradient_descent_smoother.hpp"

#include <cmath>
#include <utility>

#include "urc_path_planning/bspline_curve.hpp"
#include "urc_path_planning/path_costmap.hpp"
#include "urc_path_planning/spline_objective.hpp"
#include "control_descent.hpp"

namespace urc_path_planning
{
namespace
{
constexpr std::size_t kMaximumBacktracks = 12;

bool improveControls(
  const SplineObjective & objective, const SmoothingParameters & parameters,
  nav_msgs::msg::Path & controls, ObjectiveEvaluation & evaluation, double & movement)
{
  ControlDescent descent(controls, evaluation, parameters.maximum_step);
  if (!descent.usable()) {return false;}
  for (std::size_t attempt = 0; attempt < kMaximumBacktracks; ++attempt) {
    auto candidate = descent.trial();
    auto candidate_evaluation = objective.evaluate(candidate);
    if (descent.sufficientlyDecreases(evaluation.cost, candidate_evaluation.cost)) {
      movement = descent.movement();
      controls = std::move(candidate);
      evaluation = std::move(candidate_evaluation);
      return true;
    }
    descent.backtrack();
  }
  return false;
}
}  // namespace

GradientDescentSmoother::GradientDescentSmoother(SmoothingParameters parameters)
: parameters_(parameters)
{
}

nav_msgs::msg::Path GradientDescentSmoother::optimizeControls(
  const nav_msgs::msg::Path & original_path, const BSplineCurve & curve,
  const PathCostmap & costmap) const
{
  auto controls = original_path;
  if (controls.poses.size() < 3) {
    return controls;
  }
  const SplineObjective objective(original_path, curve, costmap, parameters_);
  auto evaluation = objective.evaluate(controls);
  if (!std::isfinite(evaluation.cost)) {
    return controls;
  }
  for (std::size_t iteration = 0; iteration < parameters_.maximum_iterations; ++iteration) {
    double movement = 0.0;
    if (!improveControls(objective, parameters_, controls, evaluation, movement) ||
      movement < parameters_.tolerance)
    {
      break;
    }
  }
  return controls;
}
}  // namespace urc_path_planning
