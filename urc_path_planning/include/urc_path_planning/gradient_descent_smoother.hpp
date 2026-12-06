#pragma once

#include <cstddef>

#include <nav_msgs/msg/path.hpp>

namespace urc_path_planning
{
struct SmoothingParameters
{
  double data_weight;
  double smoothness_weight;
  double tolerance;
  std::size_t maximum_iterations;
};

class GradientDescentSmoother
{
public:
  explicit GradientDescentSmoother(SmoothingParameters parameters);

  nav_msgs::msg::Path smooth(const nav_msgs::msg::Path & original_path) const;

private:
  SmoothingParameters parameters_;
};
}  // namespace urc_path_planning
