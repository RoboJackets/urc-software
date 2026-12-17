#ifndef URC_PATH_PLANNING__BSPLINE_CURVE_HPP_
#define URC_PATH_PLANNING__BSPLINE_CURVE_HPP_

#include <array>
#include <cstddef>
#include <vector>

#include <geometry_msgs/msg/point.hpp>
#include <nav_msgs/msg/path.hpp>

namespace urc_path_planning
{
enum class CurveType {Cubic, Polyline};

struct CurveSample
{
  std::array<std::size_t, 4> indices{};
  std::array<double, 4> weights{};
  std::size_t count = 0;
};

// Fixed parameter samples retain the control-point influences during repair.
// Polyline curves, and cubic curves with fewer than four controls, sample the
// piecewise-linear control polygon.
class BSplineCurve
{
public:
  BSplineCurve(
    const nav_msgs::msg::Path & controls, double sample_spacing,
    CurveType type, std::size_t maximum_samples);

  const std::vector<CurveSample> & samples() const {return samples_;}
  geometry_msgs::msg::Point evaluate(
    const CurveSample & sample, const nav_msgs::msg::Path & controls) const;

private:
  std::vector<CurveSample> samples_;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__BSPLINE_CURVE_HPP_
