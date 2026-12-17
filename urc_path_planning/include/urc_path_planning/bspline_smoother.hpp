#ifndef URC_PATH_PLANNING__BSPLINE_SMOOTHER_HPP_
#define URC_PATH_PLANNING__BSPLINE_SMOOTHER_HPP_

#include <cstddef>

#include <nav_msgs/msg/path.hpp>

#include "urc_path_planning/bspline_curve.hpp"

namespace urc_path_planning
{
struct BSplineParameters
{
  double sample_spacing;
  std::size_t maximum_samples = 20000;
};

class BSplineSmoother
{
public:
  // Sampling settings are validated at the pipeline boundary.
  explicit BSplineSmoother(BSplineParameters parameters);

  nav_msgs::msg::Path samplePath(
    const nav_msgs::msg::Path & control_path, CurveType type = CurveType::Cubic) const;

private:
  BSplineParameters parameters_;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__BSPLINE_SMOOTHER_HPP_
