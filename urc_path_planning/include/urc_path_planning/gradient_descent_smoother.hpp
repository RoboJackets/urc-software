#pragma once

#include <cstddef>

#include <nav_msgs/msg/path.hpp>

namespace urc_path_planning
{
class PathCostmap;
class BSplineCurve;

struct SmoothingParameters
{
  double data_weight;
  double smoothness_weight;
  double tolerance;
  std::size_t maximum_iterations;
  double obstacle_weight = 0.1;
  double maximum_step = 0.05;
};

class GradientDescentSmoother
{
public:
  // Parameters are validated by SmoothingSettings at the pipeline boundary.
  explicit GradientDescentSmoother(SmoothingParameters parameters);

  // Returns optimized controls, retaining the original A* control correspondence.
  nav_msgs::msg::Path optimizeControls(
    const nav_msgs::msg::Path & original_path, const BSplineCurve & curve,
    const PathCostmap & costmap) const;

private:
  SmoothingParameters parameters_;
};
}  // namespace urc_path_planning
