#include "urc_path_planning/planner_server.hpp"

#include <cmath>
#include <exception>
#include <functional>
#include <memory>
#include <stdexcept>
#include <utility>

#include <geometry_msgs/msg/pose_stamped.hpp>
#include <rclcpp_components/register_node_macro.hpp>

namespace planner_server
{
PlannerServer::PlannerServer(const rclcpp::NodeOptions & options)
: rclcpp::Node("planner_server", options)
{
  costmap_layer_ = declare_parameter("costmap_layer", "traversability_inflated");
  cost_policy_.lethal_cost = declare_parameter("lethal_cost", 1.0);
  cost_policy_.unknown_cost = declare_parameter("unknown_cost", 0.5);
  if (costmap_layer_.empty()) {
    throw std::invalid_argument("costmap_layer must not be empty");
  }
  if (!std::isfinite(cost_policy_.lethal_cost) || !std::isfinite(cost_policy_.unknown_cost) ||
    cost_policy_.lethal_cost <= 0.0 || cost_policy_.unknown_cost < 0.0 ||
    cost_policy_.unknown_cost >= cost_policy_.lethal_cost)
  {
    throw std::invalid_argument("unknown_cost must be in [0, lethal_cost)");
  }
  snap_policy_.goal_radius = declare_parameter("goal_snap_radius", snap_policy_.goal_radius);
  snap_policy_.boundary_radius =
    declare_parameter("boundary_snap_radius", snap_policy_.boundary_radius);
  if (!std::isfinite(snap_policy_.goal_radius) || snap_policy_.goal_radius < 0.0 ||
    !std::isfinite(snap_policy_.boundary_radius) || snap_policy_.boundary_radius < 0.0)
  {
    throw std::invalid_argument("Goal snap radii must be finite and nonnegative");
  }
  declareSmoothingParameters();
  configureInterfaces();
  RCLCPP_INFO(get_logger(), "Planner server started.");
}

void PlannerServer::configureInterfaces()
{
  plan_service_ = create_service<urc_msgs::srv::GeneratePlan>(
    "plan",
    std::bind(&PlannerServer::generatePlan, this, std::placeholders::_1, std::placeholders::_2));
  plan_publisher_ = create_publisher<nav_msgs::msg::Path>("/path", rclcpp::SystemDefaultsQoS());
  costmap_subscriber_ = create_subscription<grid_map_msgs::msg::GridMap>(
    "/costmap", rclcpp::SystemDefaultsQoS(),
    std::bind(&PlannerServer::handleCostmap, this, std::placeholders::_1));
}

void PlannerServer::handleCostmap(const grid_map_msgs::msg::GridMap::SharedPtr msg)
{
  current_costmap_ = *msg;
}

nav_msgs::msg::Path PlannerServer::makeOriginalPlan(const std::vector<astar::AStarNode> & nodes)
{
  nav_msgs::msg::Path plan;
  plan.header.frame_id = "map";
  plan.header.stamp = get_clock()->now();
  plan.poses.reserve(nodes.size());
  // The search is position-only. Imposing endpoint tangents here would require
  // a heading/curvature-constrained planner contract and vehicle turning limits.
  for (const auto & node : nodes) {
    geometry_msgs::msg::PoseStamped pose;
    pose.header = plan.header;
    pose.pose = node.getPose();
    plan.poses.push_back(std::move(pose));
  }
  return plan;
}

void PlannerServer::generatePlan(
  const std::shared_ptr<urc_msgs::srv::GeneratePlan::Request> request,
  std::shared_ptr<urc_msgs::srv::GeneratePlan::Response> response)
{
  try {
    astar::AStar planner;
    planner.setCostmapLayer(costmap_layer_);
    planner.setCostPolicy(cost_policy_);
    planner.setGoalSnapPolicy(snap_policy_);
    planner.setMap(current_costmap_);
    planner.createPlan(request->start.pose, request->goal.pose);
    if (planner.getGoalSnapDistance() > 0.0) {
      RCLCPP_WARN(
        get_logger(), "Goal cell is lethal; path ends on a traversable cell %.2f m from it",
        planner.getGoalSnapDistance());
    }
    const auto original = makeOriginalPlan(planner.getPath());
    const auto plan = smoothPlan(original, planner.costmap());
    response->path = plan;
    response->error_code = urc_msgs::srv::GeneratePlan::Response::SUCCESS;
    RCLCPP_INFO(get_logger(), "Returning plan with %zu poses", plan.poses.size());
    publishPlan(plan);
  } catch (const std::exception & error) {
    RCLCPP_ERROR(get_logger(), "Error generating plan: %s", error.what());
    response->error_code = urc_msgs::srv::GeneratePlan::Response::FAILURE;
  }
}

void PlannerServer::publishPlan(const nav_msgs::msg::Path & plan)
{
  if (plan_publisher_->get_subscription_count() > 0) {
    plan_publisher_->publish(std::make_unique<nav_msgs::msg::Path>(plan));
  }
}
}  // namespace planner_server

RCLCPP_COMPONENTS_REGISTER_NODE(planner_server::PlannerServer)
