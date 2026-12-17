#ifndef URC_PATH_PLANNING__PATH_COSTMAP_HPP_
#define URC_PATH_PLANNING__PATH_COSTMAP_HPP_

#include <optional>

#include <geometry_msgs/msg/point.hpp>
#include <nav_msgs/msg/path.hpp>

namespace astar
{
struct TraversalCostPolicy;
}

namespace grid_map_utils
{
class GridMapUtils;
}

namespace urc_path_planning
{
struct PathRisk
{
  double maximum_cost = 0.0;
  double distance_weighted_average_cost = 0.0;

  bool isNoWorseThan(const PathRisk & reference) const;
};

// Borrows an immutable map snapshot; the map must outlive this view.
// The owning planner validates the traversal policy before planning.
class PathCostmap
{
public:
  PathCostmap(
    const grid_map_utils::GridMapUtils & map, const astar::TraversalCostPolicy & policy);

  double resolution() const;
  double maximumTraversableCost() const;
  // Bilinear cost and its spatial derivative; false means unavailable map data.
  bool sampleCost(
    const geometry_msgs::msg::Point & point, double & cost,
    geometry_msgs::msg::Point & gradient) const;
  bool isRiskTraversable(const PathRisk & risk) const;
  // Uses raw crossed-cell costs and XY distance, independent of output sample spacing.
  // Maximum includes touching in-map cells; zero-length averages use the point cost.
  // Unavailable risk rejects a candidate.
  std::optional<PathRisk> evaluateRisk(const nav_msgs::msg::Path & path) const;
  bool isPathAcceptable(
    const nav_msgs::msg::Path & candidate, const nav_msgs::msg::Path & reference) const;

private:
  struct RiskAccumulator;

  bool cellCost(double x, double y, double & cost) const;
  bool accumulateSegmentRisk(
    const geometry_msgs::msg::Point & from, const geometry_msgs::msg::Point & to,
    RiskAccumulator & risk) const;

  const grid_map_utils::GridMapUtils & map_;
  double lethal_cost_;
  double unknown_cost_;
};
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__PATH_COSTMAP_HPP_
