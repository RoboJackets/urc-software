#ifndef URC_PATH_PLANNING__SPLINE_PENALTIES_HPP_
#define URC_PATH_PLANNING__SPLINE_PENALTIES_HPP_

#include "urc_path_planning/bspline_curve.hpp"
#include "urc_path_planning/spline_objective.hpp"

namespace urc_path_planning
{
geometry_msgs::msg::Point routeAnchor(
  const CurveSample & sample, const nav_msgs::msg::Path & anchor);
void addBendingPenalty(
  const nav_msgs::msg::Path & controls, double weight, ObjectiveEvaluation & result);
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__SPLINE_PENALTIES_HPP_
