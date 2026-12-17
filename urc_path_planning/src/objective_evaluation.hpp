#ifndef URC_PATH_PLANNING__OBJECTIVE_EVALUATION_HPP_
#define URC_PATH_PLANNING__OBJECTIVE_EVALUATION_HPP_

#include <vector>

#include <geometry_msgs/msg/point.hpp>

namespace urc_path_planning
{
// Objective value and its gradient with respect to each control point.
struct ObjectiveEvaluation
{
  double cost = 0.0;
  std::vector<geometry_msgs::msg::Point> gradient;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__OBJECTIVE_EVALUATION_HPP_
