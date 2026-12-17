#ifndef URC_PATH_PLANNING__PLANNER_SERVER_HPP_
#define URC_PATH_PLANNING__PLANNER_SERVER_HPP_

#include <memory>
#include <string>
#include <vector>

#include <grid_map_msgs/msg/grid_map.hpp>
#include <nav_msgs/msg/path.hpp>
#include <rclcpp/rclcpp.hpp>

#include "urc_msgs/srv/generate_plan.hpp"
#include "urc_path_planning/astar.hpp"
#include "urc_path_planning/smoothing_pipeline.hpp"

namespace planner_server
{
class PlannerServer : public rclcpp::Node
{
public:
  explicit PlannerServer(const rclcpp::NodeOptions & options);

  ~PlannerServer() override = default;

protected:
  /**
   * @brief Call the A* algorithm to generate the plan
   */
  void generatePlan(
    const std::shared_ptr<urc_msgs::srv::GeneratePlan::Request> request,
    std::shared_ptr<urc_msgs::srv::GeneratePlan::Response> response);

  /**
   * @brief Publish the plan for visualization; the service response carries the plan.
   * @param plan The plan to be published
   */
  void publishPlan(const nav_msgs::msg::Path & plan);

  void configureInterfaces();
  void declareSmoothingParameters();
  urc_path_planning::SmoothingSettings readSmoothingSettings() const;
  nav_msgs::msg::Path makeOriginalPlan(const std::vector<astar::AStarNode> & nodes);
  nav_msgs::msg::Path smoothPlan(
    const nav_msgs::msg::Path & original, const grid_map_utils::GridMapUtils & map);

  /**
   * @brief Handle the costmap data
   * @param msg The costmap data
   */
  void handleCostmap(const grid_map_msgs::msg::GridMap::SharedPtr msg);

  std::string costmap_layer_;
  astar::TraversalCostPolicy cost_policy_;
  astar::GoalSnapPolicy snap_policy_;
  grid_map_msgs::msg::GridMap current_costmap_;
  rclcpp::Subscription<grid_map_msgs::msg::GridMap>::SharedPtr costmap_subscriber_;
  rclcpp::Publisher<nav_msgs::msg::Path>::SharedPtr plan_publisher_;
  rclcpp::Service<urc_msgs::srv::GeneratePlan>::SharedPtr plan_service_;
};
}  // namespace planner_server

#endif  // URC_PATH_PLANNING__PLANNER_SERVER_HPP_
