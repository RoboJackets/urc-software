#include "spline_penalties.hpp"

#include <algorithm>
#include <array>

namespace urc_path_planning
{
geometry_msgs::msg::Point routeAnchor(
  const CurveSample & sample, const nav_msgs::msg::Path & anchor)
{
  double progress = 0.0;
  for (std::size_t index = 0; index < sample.count; ++index) {
    progress += sample.weights[index] * sample.indices[index];
  }
  // Weighted control-index progress preserves correspondence with the original route.
  progress = std::clamp(progress, 0.0, static_cast<double>(anchor.poses.size() - 1));
  const auto first = static_cast<std::size_t>(progress);
  const auto second = std::min(first + 1, anchor.poses.size() - 1);
  const auto & a = anchor.poses[first].pose.position;
  const auto & b = anchor.poses[second].pose.position;
  geometry_msgs::msg::Point point;
  point.x = a.x + (progress - first) * (b.x - a.x);
  point.y = a.y + (progress - first) * (b.y - a.y);
  return point;
}

void addBendingPenalty(
  const nav_msgs::msg::Path & controls, double weight, ObjectiveEvaluation & result)
{
  for (std::size_t index = 1; index + 1 < controls.poses.size(); ++index) {
    const auto & previous = controls.poses[index - 1].pose.position;
    const auto & current = controls.poses[index].pose.position;
    const auto & next = controls.poses[index + 1].pose.position;
    const double dx = previous.x - 2.0 * current.x + next.x;
    const double dy = previous.y - 2.0 * current.y + next.y;
    result.cost += 0.5 * weight * (dx * dx + dy * dy);
    const std::array<double, 3> coefficients{1.0, -2.0, 1.0};
    for (std::size_t neighbor = 0; neighbor < coefficients.size(); ++neighbor) {
      auto & gradient = result.gradient[index + neighbor - 1];
      gradient.x += weight * coefficients[neighbor] * dx;
      gradient.y += weight * coefficients[neighbor] * dy;
    }
  }
}
}  // namespace urc_path_planning
