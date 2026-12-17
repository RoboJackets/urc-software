#include "urc_path_planning/path_costmap.hpp"

#include <cmath>
#include <stdexcept>

#include "urc_path_planning/astar.hpp"
#include "urc_nav_common/grid_map_utils.hpp"
#include "path_geometry.hpp"

namespace urc_path_planning
{
PathCostmap::PathCostmap(
  const grid_map_utils::GridMapUtils & map, const astar::TraversalCostPolicy & policy)
: map_(map), lethal_cost_(policy.lethal_cost), unknown_cost_(policy.unknown_cost)
{
  if (!map_.hasLayer() || !std::isfinite(map_.resolution()) || map_.resolution() <= 0.0) {
    throw std::invalid_argument("Invalid smoothing costmap");
  }
}

bool PathCostmap::cellCost(double x, double y, double & cost) const
{
  float value;
  if (!std::isfinite(x) || !std::isfinite(y) || !map_.tryGetCellCost(x, y, value)) {
    return false;
  }
  cost = std::isnan(value) ? unknown_cost_ : value;
  return std::isfinite(cost);
}

double PathCostmap::resolution() const
{
  return map_.resolution();
}

double PathCostmap::maximumTraversableCost() const
{
  return std::nextafter(lethal_cost_, 0.0);
}

bool PathCostmap::sampleCost(
  const geometry_msgs::msg::Point & point, double & cost,
  geometry_msgs::msg::Point & gradient) const
{
  double center_x, center_y, center_cost;
  if (!isFinitePoint(point) || !cellCost(point.x, point.y, center_cost) ||
    !map_.tryGetCellCenter(point.x, point.y, center_x, center_y))
  {
    return false;
  }
  const double resolution = map_.resolution();
  double x0 = point.x < center_x ? center_x - resolution : center_x;
  double x1 = point.x < center_x ? center_x : center_x + resolution;
  double y0 = point.y < center_y ? center_y - resolution : center_y;
  double y1 = point.y < center_y ? center_y : center_y + resolution;
  double unused;
  // Clamp interpolation at map edges instead of inventing free terrain outside.
  if (!cellCost(x0, center_y, unused)) {x0 = center_x;}
  if (!cellCost(x1, center_y, unused)) {x1 = center_x;}
  if (!cellCost(center_x, y0, unused)) {y0 = center_y;}
  if (!cellCost(center_x, y1, unused)) {y1 = center_y;}
  double c00, c10, c01, c11;
  if (!cellCost(x0, y0, c00) || !cellCost(x1, y0, c10) ||
    !cellCost(x0, y1, c01) || !cellCost(x1, y1, c11))
  {
    return false;
  }
  const double tx = x1 == x0 ? 0.0 : (point.x - x0) / (x1 - x0);
  const double ty = y1 == y0 ? 0.0 : (point.y - y0) / (y1 - y0);
  cost = (1.0 - ty) * ((1.0 - tx) * c00 + tx * c10) +
    ty * ((1.0 - tx) * c01 + tx * c11);
  // A flat field has no directional information. Route anchoring supplies a
  // separate restoring direction; inventing a cost gradient would change map semantics.
  gradient = geometry_msgs::msg::Point{};
  gradient.x = x1 == x0 ? 0.0 : ((1.0 - ty) * (c10 - c00) + ty * (c11 - c01)) / (x1 - x0);
  gradient.y = y1 == y0 ? 0.0 : ((1.0 - tx) * (c01 - c00) + tx * (c11 - c10)) / (y1 - y0);
  return std::isfinite(cost) && isFinitePoint(gradient);
}

}  // namespace urc_path_planning
