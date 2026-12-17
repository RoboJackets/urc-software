#ifndef URC_PATH_PLANNING__CONTROL_DESCENT_HPP_
#define URC_PATH_PLANNING__CONTROL_DESCENT_HPP_

#include <nav_msgs/msg/path.hpp>

#include "objective_evaluation.hpp"

namespace urc_path_planning
{
// Borrows controls and direction; both must outlive this object.
class ControlDescent
{
public:
  ControlDescent(
    const nav_msgs::msg::Path & controls, const ObjectiveEvaluation & direction,
    double maximum_step);
  bool usable() const;
  nav_msgs::msg::Path trial() const;
  bool sufficientlyDecreases(double current_cost, double trial_cost) const;
  void backtrack();

private:
  const nav_msgs::msg::Path & controls_;
  const ObjectiveEvaluation & direction_;
  double largest_gradient_ = 0.0;
  double squared_gradient_ = 0.0;
  double scale_ = 0.0;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__CONTROL_DESCENT_HPP_
