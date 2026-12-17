#include "control_descent.hpp"

#include <algorithm>
#include <cmath>

namespace urc_path_planning
{
namespace
{
constexpr double kSufficientDecrease = 1e-4;
}

ControlDescent::ControlDescent(
  const nav_msgs::msg::Path & controls, const ObjectiveEvaluation & direction, double maximum_step)
: controls_(controls), direction_(direction)
{
  for (const auto & gradient : direction.gradient) {
    const double magnitude = std::hypot(gradient.x, gradient.y);
    largest_gradient_ = std::max(largest_gradient_, magnitude);
    squared_gradient_ += magnitude * magnitude;
  }
  if (usable()) {
    // Undo mean-objective scaling while bounding every control's displacement.
    scale_ = std::min(static_cast<double>(controls.poses.size()), maximum_step / largest_gradient_);
  }
}

bool ControlDescent::usable() const
{
  return std::isfinite(direction_.cost) && std::isfinite(squared_gradient_) &&
         largest_gradient_ > 0.0;
}

nav_msgs::msg::Path ControlDescent::trial() const
{
  auto candidate = controls_;
  for (std::size_t index = 1; index + 1 < candidate.poses.size(); ++index) {
    candidate.poses[index].pose.position.x -= scale_ * direction_.gradient[index].x;
    candidate.poses[index].pose.position.y -= scale_ * direction_.gradient[index].y;
  }
  return candidate;
}

bool ControlDescent::sufficientlyDecreases(double current_cost, double trial_cost) const
{
  return std::isfinite(trial_cost) &&
         trial_cost <= current_cost - kSufficientDecrease * scale_ * squared_gradient_;
}

double ControlDescent::movement() const {return scale_ * largest_gradient_;}
void ControlDescent::backtrack() {scale_ *= 0.5;}
}  // namespace urc_path_planning
