#include "urc_path_planning/planner_server.hpp"

#include <cstdint>
#include <exception>
#include <stdexcept>
#include <utility>

#include "urc_path_planning/path_costmap.hpp"

namespace planner_server
{
void PlannerServer::declareSmoothingParameters()
{
  const urc_path_planning::SmoothingSettings defaults;
  const auto & weights = defaults.repair_weights;
  declare_parameter<int64_t>("smoothing.maximum_samples", defaults.sampling.maximum_samples);
  declare_parameter<int64_t>("smoothing.repair.maximum_iterations", defaults.repair_iterations);
  declare_parameter("smoothing.repair.data_weight", weights.data_weight);
  declare_parameter("smoothing.repair.smoothness_weight", weights.smoothness_weight);
  declare_parameter("smoothing.repair.obstacle_weight", weights.obstacle_weight);
  declare_parameter("smoothing.repair.maximum_step", weights.maximum_step);
  declare_parameter("smoothing.bspline.enabled", true);
  declare_parameter("smoothing.bspline.sample_spacing", defaults.sampling.sample_spacing);
}

urc_path_planning::SmoothingSettings PlannerServer::readSmoothingSettings() const
{
  const auto samples = get_parameter("smoothing.maximum_samples").as_int();
  const auto repair_iterations = get_parameter("smoothing.repair.maximum_iterations").as_int();
  // Reject negative ROS values before conversion; the pipeline validates the settings.
  if (samples < 0 || repair_iterations < 0) {
    throw std::invalid_argument("Smoothing limits cannot be converted from negative values");
  }
  urc_path_planning::SmoothingSettings settings;
  settings.repair_weights = {
    get_parameter("smoothing.repair.data_weight").as_double(),
    get_parameter("smoothing.repair.smoothness_weight").as_double(),
    get_parameter("smoothing.repair.obstacle_weight").as_double(),
    get_parameter("smoothing.repair.maximum_step").as_double()};
  settings.sampling = {
    get_parameter("smoothing.bspline.sample_spacing").as_double(),
    static_cast<std::size_t>(samples)};
  settings.curve_type = get_parameter("smoothing.bspline.enabled").as_bool() ?
    urc_path_planning::CurveType::Cubic : urc_path_planning::CurveType::Polyline;
  settings.repair_iterations = static_cast<std::size_t>(repair_iterations);
  return settings;
}

nav_msgs::msg::Path PlannerServer::smoothPlan(
  const nav_msgs::msg::Path & original, const grid_map_utils::GridMapUtils & map)
{
  try {
    const urc_path_planning::PathCostmap costmap(map, cost_policy_);
    const urc_path_planning::SmoothingPipeline pipeline(readSmoothingSettings());
    auto result = pipeline.run(original, costmap);
    if (result.outcome == urc_path_planning::SmoothingOutcome::Original) {
      RCLCPP_WARN_THROTTLE(
        get_logger(), *get_clock(), 5000,
        "Keeping original A* path after smoothing: %s", result.reason.c_str());
    } else if (result.outcome == urc_path_planning::SmoothingOutcome::Repaired) {
      RCLCPP_INFO(get_logger(), "Repaired path passed collision and A* risk checks");
    }
    return std::move(result.path);
  } catch (const std::exception & error) {
    RCLCPP_WARN_THROTTLE(
      get_logger(), *get_clock(), 5000,
      "Keeping original A* path after smoothing error: %s", error.what());
    return original;
  }
}
}  // namespace planner_server
