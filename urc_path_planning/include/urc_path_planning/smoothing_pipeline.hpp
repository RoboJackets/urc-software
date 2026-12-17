#ifndef URC_PATH_PLANNING__SMOOTHING_PIPELINE_HPP_
#define URC_PATH_PLANNING__SMOOTHING_PIPELINE_HPP_

#include <string>

#include "urc_path_planning/spline_repair.hpp"

namespace urc_path_planning
{
struct SmoothingSettings
{
  SmoothingParameters optimization{0.5, 0.1, 0.001, 1000, 0.1, 0.05};
  BSplineParameters sampling{0.1, 20000};
  CurveType curve_type = CurveType::Cubic;
  std::size_t repair_iterations = 50;

  void validate() const;
};

enum class SmoothingOutcome {Optimized, Repaired, Original};

struct SmoothingResult
{
  nav_msgs::msg::Path path;
  SmoothingOutcome outcome = SmoothingOutcome::Original;
  std::string reason;
};

class SmoothingPipeline
{
public:
  // Validates settings once on construction.
  explicit SmoothingPipeline(SmoothingSettings settings);
  // Execution errors propagate to the owning planner boundary, which retains A*.
  SmoothingResult run(const nav_msgs::msg::Path & original, const PathCostmap & costmap) const;

private:
  SmoothingSettings settings_;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__SMOOTHING_PIPELINE_HPP_
