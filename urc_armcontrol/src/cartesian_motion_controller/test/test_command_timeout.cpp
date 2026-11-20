#include <chrono>
#include <limits>
#include <memory>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include "cartesian_motion_controller/cartesian_motion_controller.h"
#include "gtest/gtest.h"
#include "hardware_interface/handle.hpp"
#include "hardware_interface/loaned_command_interface.hpp"
#include "hardware_interface/loaned_state_interface.hpp"

namespace
{
class TestController : public cartesian_motion_controller::CartesianMotionController
{
public:
  using CartesianMotionController::targetFrameCallback;
};

TEST(CommandTimeout, HoldsMeasuredPositionAndZeroVelocityUntilFreshCommand)
{
  rclcpp::init(0, nullptr);
  {
    TestController controller;
    ASSERT_EQ(controller.init("timeout_test"), controller_interface::return_type::OK);
    const auto node = controller.get_node();
    const std::string description =
      R"(
      <robot name="test">
        <link name="base"/><link name="tool"/>
        <joint name="slide" type="prismatic">
          <parent link="base"/><child link="tool"/><axis xyz="1 0 0"/>
          <limit lower="-1" upper="1" effort="10" velocity="1"/>
        </joint>
      </robot>)";
    node->set_parameters(
      {
        rclcpp::Parameter("robot_description", description),
        rclcpp::Parameter("robot_base_link", "base"),
        rclcpp::Parameter("end_effector_link", "tool"),
        rclcpp::Parameter("joints", std::vector<std::string>{"slide"}),
        rclcpp::Parameter("command_interfaces", std::vector<std::string>{"position", "velocity"}),
        rclcpp::Parameter("command_timeout_s", 0.1),
        rclcpp::Parameter("solver.iterations", 2),
      });
    node->configure();
    ASSERT_EQ(node->get_current_state().label(), "inactive");
    node->set_parameter(rclcpp::Parameter("pd_gains.trans_x.p", 1.0));

    double measured = 0.1;
    double position_command = -1.0;
    double velocity_command = -1.0;
    hardware_interface::StateInterface state("slide", "position", &measured);
    hardware_interface::CommandInterface position("slide", "position", &position_command);
    hardware_interface::CommandInterface velocity("slide", "velocity", &velocity_command);
    std::vector<hardware_interface::LoanedCommandInterface> commands;
    commands.emplace_back(position);
    commands.emplace_back(velocity);
    std::vector<hardware_interface::LoanedStateInterface> states;
    states.emplace_back(state);
    controller.assign_interfaces(std::move(commands), std::move(states));
    node->activate();
    ASSERT_EQ(node->get_current_state().label(), "active");
    const auto tick = [&controller]() {
        return controller.update(rclcpp::Time(0), rclcpp::Duration::from_seconds(0.02));
      };
    ASSERT_EQ(tick(), controller_interface::return_type::OK);
    EXPECT_DOUBLE_EQ(position_command, measured);
    EXPECT_DOUBLE_EQ(velocity_command, 0.0);

    auto target = std::make_shared<geometry_msgs::msg::PoseStamped>();
    target->header.frame_id = "base";
    target->pose.position.x = 0.5;
    target->pose.orientation.w = 1.0;
    controller.targetFrameCallback(target);
    ASSERT_EQ(tick(), controller_interface::return_type::OK);
    EXPECT_GT(position_command, measured);
    EXPECT_GT(velocity_command, 0.0);

    std::this_thread::sleep_for(std::chrono::milliseconds(150));
    measured = 0.2;
    ASSERT_EQ(tick(), controller_interface::return_type::OK);
    EXPECT_DOUBLE_EQ(position_command, 0.2);
    EXPECT_DOUBLE_EQ(velocity_command, 0.0);
    measured = 0.3;
    ASSERT_EQ(tick(), controller_interface::return_type::OK);
    EXPECT_DOUBLE_EQ(position_command, 0.2);
    EXPECT_DOUBLE_EQ(velocity_command, 0.0);

    target->pose.position.x = std::numeric_limits<double>::infinity();
    controller.targetFrameCallback(target);
    ASSERT_EQ(tick(), controller_interface::return_type::OK);
    EXPECT_DOUBLE_EQ(position_command, 0.2);
    target->pose.position.x = 0.5;
    controller.targetFrameCallback(target);
    ASSERT_EQ(tick(), controller_interface::return_type::OK);
    EXPECT_GT(position_command, measured);
    EXPECT_GT(velocity_command, 0.0);
    node->deactivate();
  }
  rclcpp::shutdown();
}
}  // namespace
