#ifndef REFERENCE_TRAJECTORY_HPP_
#define REFERENCE_TRAJECTORY_HPP_

#include "urc_trajectory_following/mpc/swerve_model.hpp"

#include <Eigen/Dense>

#include <cstddef>
#include <vector>

namespace mpc
{
struct ReferenceParams
{
  double dt;                    // s, prediction interval
  int horizon_steps;            // number of prediction intervals
  double speed;                 // m/s along the path
  double heading_chord_length;  // m, path distance over which the heading is measured
};

/** Reference states (size N + 1) and the body-frame inputs that reproduce them (size N). */
struct Reference
{
  std::vector<State> states;
  std::vector<Input> inputs;
};

/**
 * Samples a time-parameterized reference along a planar path.
 *
 * The path is a polyline of map-frame positions. The reference starts at the point of the
 * path closest to the rover and advances at a constant speed, holding the final point once
 * the path ends. Heading follows the path direction, measured over a chord rather than a
 * single segment so that staircase grid paths do not make it jitter. Reference yaw is
 * unwrapped to be continuous and to start within pi of the rover's yaw.
 *
 * Progress along the path only moves forward, so a path that doubles back near itself is not
 * shortcut. Not thread safe.
 */
class ReferenceGenerator
{
public:
  /** @throws std::invalid_argument if the path is empty or a parameter is out of range */
  ReferenceGenerator(const std::vector<Eigen::Vector2d> & path, const ReferenceParams & params);

  Reference generate(const State & current_state);

private:
  Eigen::Vector2d pointAt(double arc_length) const;
  double headingAt(double arc_length) const;
  void updateProgress(const Eigen::Vector2d & position);

  ReferenceParams params_;
  std::vector<Eigen::Vector2d> points_;
  std::vector<double> arc_lengths_;
  std::size_t segment_index_ = 0;
  double progress_ = 0.0;
};
}  // namespace mpc

#endif  // REFERENCE_TRAJECTORY_HPP_
