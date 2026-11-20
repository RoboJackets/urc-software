#include "urc_trajectory_following/mpc/mpc_controller.hpp"

#include <tf2/LinearMath/Transform.h>
#include <tf2/utils.h>
#include <tf2_geometry_msgs/tf2_geometry_msgs.hpp>

#include <cmath>
#include <stdexcept>
#include <utility>
#include <vector>

namespace mpc
{
namespace
{
constexpr int kLogThrottleMs = 2000;

// The QP subtracts yaw directly, so the measured yaw is moved next to the planned one.
double unwrapNear(double yaw, double reference)
{
  return reference + std::remainder(yaw - reference, 2.0 * M_PI);
}

std::vector<Eigen::Vector2d> toPolyline(const nav_msgs::msg::Path & path)
{
  std::vector<Eigen::Vector2d> points;
  points.reserve(path.poses.size());
  for (const auto & pose : path.poses) {
    points.emplace_back(pose.pose.position.x, pose.pose.position.y);
  }
  return points;
}

std::vector<Input> shiftedForward(const std::vector<Input> & inputs)
{
  std::vector<Input> shifted(inputs.begin() + 1, inputs.end());
  shifted.push_back(inputs.back());
  return shifted;
}

ReferenceParams referenceParams(const MpcControllerParams & params)
{
  return {
    params.problem.dt, params.problem.horizon_steps, params.reference_speed,
    params.heading_chord_length};
}

// lookup_transform in the follower returns a default transform when TF fails.
bool hasPose(const geometry_msgs::msg::TransformStamped & transform)
{
  return !transform.header.frame_id.empty();
}
}  // namespace

MpcController::MpcController(const MpcControllerParams & params)
: params_(params), problem_(params.problem)
{
  if (params.reference_speed < 0.0 || params.heading_chord_length <= 0.0) {
    throw std::invalid_argument(
            "MPC reference speed must be non-negative and the heading chord length positive");
  }
}

void MpcController::setPath(const nav_msgs::msg::Path & path)
{
  path_frame_ = path.header.frame_id;
  previous_plan_.reset();
  reference_.reset();
  if (!path.poses.empty()) {
    reference_.emplace(toPolyline(path), referenceParams(params_));
  }
}

trajectory_following::TrajectoryOutput MpcController::getCommandVelocity(
  const rclcpp::Logger & logger,
  const geometry_msgs::msg::TransformStamped & map_to_base_link)
{
  std::optional<ProblemInputs> inputs;
  std::optional<Prediction> plan;
  if (hasPose(map_to_base_link) && reference_) {
    const State state = measuredState(map_to_base_link);
    inputs = problemInputs(state, reference_->generate(state));
    try {
      plan = solve(logger, *inputs);
    } catch (const std::runtime_error & error) {
      solver_.reset();
      RCLCPP_ERROR_THROTTLE(
        logger, log_clock_, kLogThrottleMs, "MPC solver error: %s", error.what());
    }
  } else {
    RCLCPP_WARN_THROTTLE(logger, log_clock_, kLogThrottleMs, "MPC has no pose or path; braking");
  }

  previous_plan_ = plan;
  applied_input_ = plan ? plan->inputs.front() : brakingInput();
  return makeOutput(map_to_base_link, inputs, plan);
}

trajectory_following::TrajectoryOutput MpcController::makeOutput(
  const geometry_msgs::msg::TransformStamped & map_to_base_link,
  const std::optional<ProblemInputs> & inputs, const std::optional<Prediction> & plan) const
{
  std_msgs::msg::Header map_header;
  map_header.stamp = map_to_base_link.header.stamp;
  map_header.frame_id = path_frame_;

  trajectory_following::TrajectoryOutput output;
  output.cmd_vel.header.stamp = map_to_base_link.header.stamp;
  output.cmd_vel.header.frame_id = map_to_base_link.header.frame_id;
  output.cmd_vel.twist.linear.x = applied_input_.x();
  output.cmd_vel.twist.linear.y = applied_input_.y();
  output.cmd_vel.twist.angular.z = applied_input_.z();

  output.tracking_point.header = map_header;
  if (inputs) {
    const Eigen::Vector2d tracking =
      plan ? plan->states.back().head<2>() : inputs->initial_state.head<2>();
    output.tracking_point.point.x = tracking.x();
    output.tracking_point.point.y = tracking.y();
  }
  return output;
}

State MpcController::measuredState(
  const geometry_msgs::msg::TransformStamped & map_to_base_link) const
{
  tf2::Transform map_to_base;
  tf2::fromMsg(map_to_base_link.transform, map_to_base);
  const tf2::Transform base_in_map = map_to_base.inverse();
  double yaw = tf2::getYaw(base_in_map.getRotation());
  if (previous_plan_) {
    yaw = unwrapNear(yaw, previous_plan_->states.front().z());
  }
  return {base_in_map.getOrigin().x(), base_in_map.getOrigin().y(), yaw};
}

ProblemInputs MpcController::problemInputs(const State & state, Reference reference) const
{
  ProblemInputs inputs;
  inputs.initial_state = state;
  inputs.previous_input = applied_input_;
  if (previous_plan_) {
    // Last cycle's x_1 .. x_N and u_1 .. u_{N-1} are this cycle's x_0 .. x_{N-1} and u_0 ..
    inputs.nominal_states = previous_plan_->states;
    inputs.nominal_inputs = shiftedForward(previous_plan_->inputs);
  } else {
    inputs.nominal_inputs = reference.inputs;
    inputs.nominal_states = rollout(state, reference.inputs, params_.problem.dt);
    inputs.nominal_states.pop_back();
  }
  inputs.reference = std::move(reference);
  return inputs;
}

std::optional<Prediction> MpcController::solve(
  const rclcpp::Logger & logger, const ProblemInputs & inputs)
{
  const QpData qp = problem_.assemble(inputs);
  if (!solver_) {
    solver_ = std::make_unique<QpSolver>(
      qp.upper_hessian, qp.linear_cost, qp.constraints, qp.lower_bound, qp.upper_bound,
      QpSolverSettings{});
  } else {
    solver_->updateMatrices(qp.upper_hessian, qp.constraints);
    solver_->updateVectors(qp.linear_cost, qp.lower_bound, qp.upper_bound);
    if (previous_plan_) {
      solver_->warmStart(warm_primal_, warm_dual_);
    }
  }

  const QpSolution solution = solver_->solve();
  if (!solution.usable() || !solution.primal.allFinite()) {
    RCLCPP_WARN_THROTTLE(
      logger, log_clock_, kLogThrottleMs, "MPC solve unusable (status %d); braking",
      static_cast<int>(solution.status));
    return std::nullopt;
  }
  RCLCPP_DEBUG(logger, "MPC solved in %d OSQP iterations", solution.iterations);
  warm_primal_ = problem_.shiftForward(solution.primal);
  warm_dual_ = problem_.shiftForward(solution.dual);
  return problem_.unpack(solution.primal);
}

Input MpcController::brakingInput() const
{
  const Input max_change = params_.problem.limits.max_input_rate * params_.problem.dt;
  return applied_input_ - applied_input_.cwiseMax(-max_change).cwiseMin(max_change);
}
}  // namespace mpc
