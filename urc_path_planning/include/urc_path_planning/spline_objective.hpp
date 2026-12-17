#ifndef URC_PATH_PLANNING__SPLINE_OBJECTIVE_HPP_
#define URC_PATH_PLANNING__SPLINE_OBJECTIVE_HPP_

#include <vector>

#include <geometry_msgs/msg/point.hpp>
#include <nav_msgs/msg/path.hpp>

#include "urc_path_planning/gradient_descent_smoother.hpp"

namespace urc_path_planning
{
class BSplineCurve;
class PathCostmap;

struct ObjectiveEvaluation
{
  double cost = 0.0;
  std::vector<geometry_msgs::msg::Point> gradient;
};

// Curve-to-route displacement, control second differences, and sampled curve risk.
class SplineObjective
{
public:
  SplineObjective(
    const nav_msgs::msg::Path & anchor, const BSplineCurve & curve,
    const PathCostmap & costmap, SmoothingParameters parameters);

  ObjectiveEvaluation evaluate(const nav_msgs::msg::Path & controls) const;

private:
  void addCurveCosts(
    const nav_msgs::msg::Path & controls, ObjectiveEvaluation & result) const;

  const nav_msgs::msg::Path & anchor_;
  const BSplineCurve & curve_;
  const PathCostmap & costmap_;
  SmoothingParameters parameters_;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__SPLINE_OBJECTIVE_HPP_
