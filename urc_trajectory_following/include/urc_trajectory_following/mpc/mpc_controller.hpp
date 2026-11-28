#ifndef MPC_CONTROLLER_HPP_
#define MPC_CONTROLLER_HPP_

#include "urc_trajectory_following/mpc/mpc_problem.hpp"
#include "urc_trajectory_following/mpc/qp_solver.hpp"
#include "urc_trajectory_following/mpc/reference_trajectory.hpp"
#include "urc_trajectory_following/trajectory_controller.hpp"

#include <rclcpp/clock.hpp>

#include <memory>
#include <optional>
#include <string>

namespace mpc
{
struct MpcControllerParams
{
  MpcProblemSettings problem;   // dt is also the control period
  double reference_speed;       // m/s along the path
  double heading_chord_length;  // m
};

/**
 * Linear time-varying MPC behind the TrajectoryController interface.
 *
 * Every call linearizes the swerve model about the previous plan shifted one step, solves the
 * QP with OSQP warm-started from that shift, and returns only the first command. The path must
 * be in the map frame. When no usable solution exists the command ramps to zero within the
 * acceleration limits. getCommandVelocity must be called once per control period.
 */
class MpcController : public trajectory_following::TrajectoryController
{
public:
  /** @throws std::invalid_argument if a parameter is out of range */
  explicit MpcController(const MpcControllerParams & params);

  void setPath(const nav_msgs::msg::Path & path) override;

  trajectory_following::TrajectoryOutput getCommandVelocity(
    const rclcpp::Logger & logger,
    const geometry_msgs::msg::TransformStamped & map_to_base_link) override;

private:
  State measuredState(const geometry_msgs::msg::TransformStamped & map_to_base_link) const;
  ProblemInputs problemInputs(const State & state, Reference reference) const;
  std::optional<Prediction> solve(const rclcpp::Logger & logger, const ProblemInputs & inputs);
  Input brakingInput() const;
  trajectory_following::TrajectoryOutput makeOutput(
    const geometry_msgs::msg::TransformStamped & map_to_base_link,
    const std::optional<ProblemInputs> & inputs, const std::optional<Prediction> & plan) const;

  MpcControllerParams params_;
  MpcProblem problem_;
  std::optional<ReferenceGenerator> reference_;
  std::unique_ptr<QpSolver> solver_;
  std::optional<Prediction> previous_plan_;
  Eigen::VectorXd warm_primal_;
  Eigen::VectorXd warm_dual_;
  Input applied_input_ = Input::Zero();
  std::string path_frame_;
  rclcpp::Clock log_clock_{RCL_STEADY_TIME};
};
}  // namespace mpc

#endif  // MPC_CONTROLLER_HPP_
