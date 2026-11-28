#include "urc_trajectory_following/trajectory_factory.hpp"

#include "urc_trajectory_following/lqr/lqr_tracker.hpp"
#include "urc_trajectory_following/mpc/mpc_controller.hpp"
#include "urc_trajectory_following/pure_pursuit/pure_pursuit.hpp"

#include <stdexcept>
#include <string>
#include <vector>

namespace trajectory_following
{
namespace
{
constexpr char kPurePursuit[] = "pure_pursuit";
constexpr char kLqr[] = "lqr";
constexpr char kMpc[] = "mpc";

Eigen::Vector3d vector3Parameter(const rclcpp::Node & node, const std::string & name)
{
  const std::vector<double> values = node.get_parameter(name).as_double_array();
  if (values.size() != 3) {
    throw std::invalid_argument(name + " must have exactly three values");
  }
  return {values[0], values[1], values[2]};
}

std::unique_ptr<TrajectoryController> createMpc(const rclcpp::Node & node)
{
  mpc::MpcControllerParams params;
  params.problem.dt = node.get_parameter("control_period").as_double();
  params.problem.horizon_steps =
    static_cast<int>(node.get_parameter("mpc_horizon_steps").as_int());
  params.problem.weights = {
    vector3Parameter(node, "mpc_state_weights"),
    vector3Parameter(node, "mpc_terminal_state_weights"),
    vector3Parameter(node, "mpc_input_tracking_weights"),
    vector3Parameter(node, "mpc_input_rate_weights")};
  params.problem.limits = {
    vector3Parameter(node, "mpc_max_velocity"),
    vector3Parameter(node, "mpc_max_acceleration")};
  params.reference_speed = node.get_parameter("desired_linear_velocity").as_double();
  params.heading_chord_length = node.get_parameter("mpc_heading_chord_length").as_double();
  return std::make_unique<mpc::MpcController>(params);
}
}  // namespace

bool TrajectoryFactory::supports(const std::string & controller_type)
{
  return controller_type == kPurePursuit || controller_type == kLqr || controller_type == kMpc;
}

std::unique_ptr<TrajectoryController> TrajectoryFactory::create(
  const std::string & controller_type,
  const rclcpp::Node & node)
{
  if (controller_type == kPurePursuit) {
    pure_pursuit::PurePursuitParams params{
      node.get_parameter("lookahead_distance").as_double(),
      node.get_parameter("desired_linear_velocity").as_double(),
      node.get_parameter("max_angular_velocity").as_double(),
      node.get_parameter("heading_alignment_tolerance").as_double(),
      node.get_parameter("enable_swerve_motion").as_bool()
    };
    return std::make_unique<pure_pursuit::PurePursuit>(params);
  }
  if (controller_type == kLqr) {
    lqr::LqrParams params{
      node.get_parameter("desired_linear_velocity").as_double(),
      node.get_parameter("max_angular_velocity").as_double(),
      node.get_parameter("heading_alignment_tolerance").as_double(),
      node.get_parameter("lookahead_distance").as_double(),
      node.get_parameter("control_period").as_double(),
      node.get_parameter("lqr_max_lateral_error").as_double(),
      node.get_parameter("lqr_max_heading_error").as_double(),
      node.get_parameter("lqr_max_angular_correction").as_double()
    };
    return std::make_unique<lqr::LqrTracker>(params);
  }
  if (controller_type == kMpc) {
    return createMpc(node);
  }

  throw std::invalid_argument("Unsupported trajectory controller: " + controller_type);
}
}  // namespace trajectory_following
