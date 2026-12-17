#ifndef URC_PATH_PLANNING__SPLINE_REPAIR_OBJECTIVE_HPP_
#define URC_PATH_PLANNING__SPLINE_REPAIR_OBJECTIVE_HPP_

#include <vector>

#include <nav_msgs/msg/path.hpp>

#include "urc_path_planning/bspline_curve.hpp"
#include "urc_path_planning/path_costmap.hpp"
#include "urc_path_planning/spline_repair.hpp"
#include "objective_evaluation.hpp"

namespace urc_path_planning
{
struct RepairContext
{
  const nav_msgs::msg::Path & anchor;
  const PathCostmap & costmap;
  PathRisk reference_risk;
  const SplineRepairParameters & parameters;
};

class SplineRepairObjective
{
public:
  SplineRepairObjective(
    const RepairContext & context, const nav_msgs::msg::Path & controls,
    const nav_msgs::msg::Path & sampled_path, const PathRisk & current_risk);

  ObjectiveEvaluation evaluate(const nav_msgs::msg::Path & controls) const;
  ObjectiveEvaluation evaluateFeasibility(const nav_msgs::msg::Path & controls) const;

private:
  struct Target
  {
    CurveSample sample;
    double cost_limit;
  };

  void selectTargets(
    const nav_msgs::msg::Path & controls, const nav_msgs::msg::Path & sampled_path,
    const PathRisk & current_risk);
  void freezeInactive(ObjectiveEvaluation & result) const;

  const RepairContext & context_;
  BSplineCurve curve_;
  std::vector<Target> targets_;
  std::vector<bool> active_controls_;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__SPLINE_REPAIR_OBJECTIVE_HPP_
