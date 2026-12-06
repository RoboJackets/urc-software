#include "urc_trajectory_following/mpc/reference_trajectory.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace mpc
{
namespace
{
constexpr double kMinSegmentLength = 1e-6;  // m, closer points are treated as duplicates

double wrapAngle(double angle) {return std::remainder(angle, 2.0 * M_PI);}

std::vector<Eigen::Vector2d> withoutDuplicates(const std::vector<Eigen::Vector2d> & path)
{
  std::vector<Eigen::Vector2d> unique;
  for (const Eigen::Vector2d & point : path) {
    if (unique.empty() || (point - unique.back()).norm() >= kMinSegmentLength) {
      unique.push_back(point);
    }
  }
  return unique;
}

void requireValid(const ReferenceParams & params)
{
  if (params.dt <= 0.0 || params.horizon_steps < 1 || params.speed < 0.0 ||
    params.heading_chord_length <= 0.0)
  {
    throw std::invalid_argument("reference parameters out of range");
  }
}

void unwrapHeadings(std::vector<double> & headings, double reference_yaw)
{
  double previous = reference_yaw;
  for (double & heading : headings) {
    heading = previous + wrapAngle(heading - previous);
    previous = heading;
  }
}

// Inverts State step() exactly, so rolling out the result reproduces the states.
std::vector<Input> inputsBetween(const std::vector<State> & states, double dt)
{
  std::vector<Input> inputs;
  inputs.reserve(states.size() - 1);
  for (std::size_t k = 0; k + 1 < states.size(); ++k) {
    const Eigen::Vector2d map_velocity = (states[k + 1].head<2>() - states[k].head<2>()) / dt;
    Input input;
    input.head<2>() = Eigen::Rotation2Dd(-states[k].z()) * map_velocity;
    input.z() = (states[k + 1].z() - states[k].z()) / dt;
    inputs.push_back(input);
  }
  return inputs;
}
}  // namespace

ReferenceGenerator::ReferenceGenerator(
  const std::vector<Eigen::Vector2d> & path, const ReferenceParams & params)
: params_(params), points_(withoutDuplicates(path))
{
  requireValid(params);
  if (points_.empty()) {
    throw std::invalid_argument("reference path is empty");
  }
  arc_lengths_.assign(points_.size(), 0.0);
  for (std::size_t i = 1; i < points_.size(); ++i) {
    arc_lengths_[i] = arc_lengths_[i - 1] + (points_[i] - points_[i - 1]).norm();
  }
}

Eigen::Vector2d ReferenceGenerator::pointAt(double arc_length) const
{
  if (points_.size() == 1) {
    return points_.front();
  }
  const double s = std::clamp(arc_length, 0.0, arc_lengths_.back());
  const auto after = std::upper_bound(arc_lengths_.begin(), arc_lengths_.end(), s);
  const std::size_t segment =
    std::min<std::size_t>(after - arc_lengths_.begin(), points_.size() - 1) - 1;
  const double fraction =
    (s - arc_lengths_[segment]) / (arc_lengths_[segment + 1] - arc_lengths_[segment]);
  return points_[segment] + fraction * (points_[segment + 1] - points_[segment]);
}

double ReferenceGenerator::headingAt(double arc_length) const
{
  // Past the last full chord the heading is held, so it does not collapse at the path end.
  const double last_chord_start =
    std::max(0.0, arc_lengths_.back() - params_.heading_chord_length);
  const double start = std::min(arc_length, last_chord_start);
  const Eigen::Vector2d chord =
    pointAt(start + params_.heading_chord_length) - pointAt(start);
  return std::atan2(chord.y(), chord.x());
}

void ReferenceGenerator::updateProgress(const Eigen::Vector2d & position)
{
  if (points_.size() == 1) {
    return;
  }
  double best_distance = std::numeric_limits<double>::max();
  std::size_t best_segment = segment_index_;
  for (std::size_t i = segment_index_; i + 1 < points_.size(); ++i) {
    const Eigen::Vector2d segment = points_[i + 1] - points_[i];
    const double fraction =
      std::clamp((position - points_[i]).dot(segment) / segment.squaredNorm(), 0.0, 1.0);
    const double distance = (points_[i] + fraction * segment - position).norm();
    if (distance < best_distance) {
      best_distance = distance;
      best_segment = i;
      progress_ = arc_lengths_[i] + fraction * segment.norm();
    }
  }
  segment_index_ = best_segment;
}

Reference ReferenceGenerator::generate(const State & current_state)
{
  updateProgress(current_state.head<2>());

  const bool has_direction = points_.size() > 1;
  const double spacing = params_.speed * params_.dt;
  Reference reference;
  std::vector<double> headings;
  for (int k = 0; k <= params_.horizon_steps; ++k) {
    const double arc_length = progress_ + k * spacing;
    const Eigen::Vector2d position = pointAt(arc_length);
    reference.states.emplace_back(position.x(), position.y(), 0.0);
    headings.push_back(has_direction ? headingAt(arc_length) : current_state.z());
  }

  unwrapHeadings(headings, current_state.z());
  for (std::size_t k = 0; k < headings.size(); ++k) {
    reference.states[k].z() = headings[k];
  }
  reference.inputs = inputsBetween(reference.states, params_.dt);
  return reference;
}
}  // namespace mpc
