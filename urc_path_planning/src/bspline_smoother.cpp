#include "urc_path_planning/bspline_smoother.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <stdexcept>
#include <utility>
#include <vector>

#include <geometry_msgs/msg/point.hpp>
#include <geometry_msgs/msg/pose_stamped.hpp>

#include "path_geometry.hpp"

namespace urc_path_planning
{
namespace
{
using Point = geometry_msgs::msg::Point;

constexpr std::size_t kDegree = 3;
constexpr std::size_t kMinimumControlPoints = kDegree + 1;
constexpr double kEpsilon = 1e-9;

Point interpolate(const Point & first, const Point & second, double ratio)
{
  Point point;
  point.x = first.x + ratio * (second.x - first.x);
  point.y = first.y + ratio * (second.y - first.y);
  point.z = first.z + ratio * (second.z - first.z);
  return point;
}

std::vector<Point> resampleByArcLength(
  const std::vector<Point> & dense_curve,
  double sample_spacing, std::size_t maximum_samples)
{
  std::vector<double> cumulative_distance(dense_curve.size(), 0.0);
  for (std::size_t index = 1; index < dense_curve.size(); ++index) {
    cumulative_distance[index] = cumulative_distance[index - 1] +
      pointDistance(dense_curve[index - 1], dense_curve[index]);
  }

  const double total_length = cumulative_distance.back();
  if (total_length <= kEpsilon) {
    return {};
  }

  const double sample_count = std::ceil(total_length / sample_spacing) + 1;
  if (!std::isfinite(sample_count) || sample_count > static_cast<double>(maximum_samples)) {
    throw std::length_error("Spline output exceeds smoothing.maximum_samples");
  }
  std::vector<Point> samples;
  samples.reserve(static_cast<std::size_t>(sample_count));
  samples.push_back(dense_curve.front());

  std::size_t segment = 1;
  for (double target = sample_spacing; target < total_length; target += sample_spacing) {
    while (segment < cumulative_distance.size() && cumulative_distance[segment] < target) {
      ++segment;
    }

    if (segment >= cumulative_distance.size()) {
      break;
    }

    const double segment_start = cumulative_distance[segment - 1];
    const double segment_length = cumulative_distance[segment] - segment_start;
    if (segment_length <= kEpsilon) {
      continue;
    }

    const double ratio = (target - segment_start) / segment_length;
    samples.push_back(interpolate(dense_curve[segment - 1], dense_curve[segment], ratio));
  }

  if (pointDistance(samples.back(), dense_curve.back()) > kEpsilon) {
    samples.push_back(dense_curve.back());
  } else {
    samples.back() = dense_curve.back();
  }

  return samples;
}

void setTangentOrientations(nav_msgs::msg::Path & path)
{
  for (std::size_t index = 0; index < path.poses.size(); ++index) {
    const std::size_t previous_index = index == 0 ? index : index - 1;
    const std::size_t next_index =
      index + 1 < path.poses.size() ? index + 1 : index;
    const Point & previous = path.poses[previous_index].pose.position;
    const Point & next = path.poses[next_index].pose.position;
    const double delta_x = next.x - previous.x;
    const double delta_y = next.y - previous.y;

    if (std::hypot(delta_x, delta_y) <= kEpsilon) {
      path.poses[index].pose.orientation.w = 1.0;
      continue;
    }

    const double yaw = std::atan2(delta_y, delta_x);
    path.poses[index].pose.orientation.z = std::sin(yaw / 2.0);
    path.poses[index].pose.orientation.w = std::cos(yaw / 2.0);
  }
}
}  // namespace

BSplineSmoother::BSplineSmoother(BSplineParameters parameters)
: parameters_(parameters)
{
}

nav_msgs::msg::Path BSplineSmoother::samplePath(
  const nav_msgs::msg::Path & control_path, CurveType type) const
{
  if (type == CurveType::Polyline || control_path.poses.size() < kMinimumControlPoints) {
    return control_path;
  }

  const BSplineCurve curve(
    control_path, parameters_.sample_spacing, CurveType::Cubic, parameters_.maximum_samples);
  std::vector<Point> dense_curve;
  dense_curve.reserve(curve.samples().size());
  for (const auto & sample : curve.samples()) {
    dense_curve.push_back(curve.evaluate(sample, control_path));
  }
  const std::vector<Point> samples =
    resampleByArcLength(dense_curve, parameters_.sample_spacing, parameters_.maximum_samples);
  if (samples.size() < 2) {
    return control_path;
  }

  nav_msgs::msg::Path smoothed_path;
  smoothed_path.header = control_path.header;
  smoothed_path.poses.reserve(samples.size());
  for (const Point & point : samples) {
    geometry_msgs::msg::PoseStamped pose;
    pose.header = control_path.header;
    pose.pose.position = point;
    smoothed_path.poses.push_back(std::move(pose));
  }

  setTangentOrientations(smoothed_path);
  smoothed_path.poses.front() = control_path.poses.front();
  smoothed_path.poses.back() = control_path.poses.back();
  return smoothed_path;
}
}  // namespace urc_path_planning
