#ifndef URC_PATH_PLANNING__SPLINE_REPAIR_OBJECTIVE_HPP_
#define URC_PATH_PLANNING__SPLINE_REPAIR_OBJECTIVE_HPP_

#include <vector>

#include "urc_path_planning/path_costmap.hpp"
#include "urc_path_planning/spline_objective.hpp"
#include "urc_path_planning/spline_repair.hpp"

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
  void selectTargets(
    const nav_msgs::msg::Path & controls, const nav_msgs::msg::Path & sampled_path,
    const PathRisk & current_risk);
  void freezeInactive(ObjectiveEvaluation & result) const;

  const RepairContext & context_;
  BSplineCurve curve_;
  struct Target
  {
    CurveSample sample;
    double cost_limit;
  };
  std::vector<Target> targets_;
  std::vector<bool> active_controls_;
};

}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__SPLINE_REPAIR_OBJECTIVE_HPP_
