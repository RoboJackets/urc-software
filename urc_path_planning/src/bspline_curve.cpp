#include "urc_path_planning/bspline_curve.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <stdexcept>
#include <vector>

#include "path_geometry.hpp"

namespace urc_path_planning
{
namespace
{
constexpr std::size_t kDegree = 3;
constexpr std::size_t kSamplesPerSpan = 20;

std::vector<double> createKnots(std::size_t count)
{
  std::vector<double> knots(count + kDegree + 1, 0.0);
  for (std::size_t index = kDegree + 1; index < count; ++index) {
    knots[index] = static_cast<double>(index - kDegree) / (count - kDegree);
  }
  std::fill(knots.begin() + count, knots.end(), 1.0);
  return knots;
}

CurveSample cubicBasis(double parameter, std::size_t span, const std::vector<double> & knots)
{
  std::array<std::array<double, 4>, 4> coefficients{};
  CurveSample sample;
  sample.count = 4;
  for (std::size_t index = 0; index <= kDegree; ++index) {
    coefficients[index][index] = 1.0;
    sample.indices[index] = span - kDegree + index;
  }
  for (std::size_t level = 1; level <= kDegree; ++level) {
    for (std::size_t index = kDegree; index >= level; --index) {
      const std::size_t knot_index = span - kDegree + index;
      const double denominator = knots[knot_index + kDegree - level + 1] - knots[knot_index];
      const double ratio = denominator > 0.0 ? (parameter - knots[knot_index]) / denominator : 0.0;
      for (std::size_t basis = 0; basis <= kDegree; ++basis) {
        coefficients[index][basis] = (1.0 - ratio) * coefficients[index - 1][basis] +
          ratio * coefficients[index][basis];
      }
    }
  }
  sample.weights = coefficients[kDegree];
  return sample;
}

std::size_t sampleCount(double length, double spacing, std::size_t minimum, std::size_t budget)
{
  const double count = std::max(static_cast<double>(minimum), std::ceil(length / spacing));
  if (!std::isfinite(count) || count >= static_cast<double>(budget)) {
    throw std::length_error("Spline sampling exceeds smoothing.maximum_samples");
  }
  return static_cast<std::size_t>(count);
}
}  // namespace

BSplineCurve::BSplineCurve(
  const nav_msgs::msg::Path & controls, double sample_spacing,
  CurveType type, std::size_t maximum_samples)
{
  // This public sampler also serves callers outside the validated planning pipeline.
  if (!std::isfinite(sample_spacing) || sample_spacing <= 0.0 || maximum_samples < 2) {
    throw std::invalid_argument("Invalid curve sampling parameters");
  }
  if (controls.poses.empty()) {
    return;
  }
  const std::size_t count = controls.poses.size();
  const bool use_cubic = type == CurveType::Cubic && count > kDegree;
  const auto knots = use_cubic ? createKnots(count) : std::vector<double>{};
  const std::size_t first_span = use_cubic ? kDegree : 0;
  const std::size_t end_span = use_cubic ? count : count - 1;
  for (std::size_t span = first_span; span < end_span; ++span) {
    double length = 0.0;
    const std::size_t start = use_cubic ? span - kDegree : span;
    for (std::size_t index = start; index < (use_cubic ? span : span + 1); ++index) {
      length += pointDistance(
        controls.poses[index].pose.position,
        controls.poses[index + 1].pose.position);
    }
    const auto steps = sampleCount(
      use_cubic ? kDegree * length : length, sample_spacing,
      use_cubic ? kSamplesPerSpan : 1, maximum_samples - samples_.size());
    for (std::size_t step = 0; step < steps; ++step) {
      const double ratio = static_cast<double>(step) / steps;
      if (use_cubic) {
        samples_.push_back(
          cubicBasis(
            knots[span] + ratio * (knots[span + 1] - knots[span]), span, knots));
      } else {
        samples_.push_back({{span, span + 1, 0, 0}, {1.0 - ratio, ratio, 0.0, 0.0}, 2});
      }
    }
  }
  CurveSample last;
  last.count = 1;
  last.indices[0] = count - 1;
  last.weights[0] = 1.0;
  samples_.push_back(last);
}

geometry_msgs::msg::Point BSplineCurve::evaluate(
  const CurveSample & sample, const nav_msgs::msg::Path & controls) const
{
  geometry_msgs::msg::Point point;
  for (std::size_t index = 0; index < sample.count; ++index) {
    const auto & control = controls.poses[sample.indices[index]].pose.position;
    point.x += sample.weights[index] * control.x;
    point.y += sample.weights[index] * control.y;
    point.z += sample.weights[index] * control.z;
  }
  return point;
}
}  // namespace urc_path_planning
