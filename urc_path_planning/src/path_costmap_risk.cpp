#include "urc_path_planning/path_costmap.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <limits>

#include "urc_nav_common/grid_map_utils.hpp"
#include "path_geometry.hpp"

namespace urc_path_planning
{
namespace
{
double boundaryOffset(double coordinate, double center, double resolution)
{
  const double offset = coordinate - center;
  const double roundoff = 16.0 * std::numeric_limits<double>::epsilon() *
    std::max({1.0, std::abs(coordinate), std::abs(center), resolution});
  return std::abs(std::abs(offset) - resolution / 2.0) <= roundoff ?
         std::copysign(resolution, offset) : 0.0;
}

struct AxisTraversal
{
  double center;
  double step;
  double next_crossing;
  double crossing_interval;
  std::int64_t remaining;

  double nextCrossing() const
  {
    return remaining == 0 ? std::numeric_limits<double>::infinity() : next_crossing;
  }

  void advance()
  {
    center += step;
    next_crossing += crossing_interval;
    remaining += step > 0.0 ? -1 : 1;
  }
};

AxisTraversal makeAxis(
  double from, double to, double first_center, double last_center, double resolution)
{
  const double delta = to - from;
  const double step = std::copysign(resolution, delta);
  const double infinity = std::numeric_limits<double>::infinity();
  return {
    first_center, step,
    delta == 0.0 ? infinity : (first_center + step / 2.0 - from) / delta,
    delta == 0.0 ? infinity : resolution / std::abs(delta),
    static_cast<std::int64_t>(std::llround((last_center - first_center) / resolution))
  };
}
}  // namespace

struct PathCostmap::RiskAccumulator
{
  double maximum_cost = -std::numeric_limits<double>::infinity();
  long double weighted_cost = 0.0;
  long double distance = 0.0;

  void add(double cost, long double length)
  {
    maximum_cost = std::max(maximum_cost, cost);
    weighted_cost += cost * length;
    distance += length;
  }

  bool includeCellMaximum(
    const PathCostmap & map, double x, double y, double offset_x, double offset_y)
  {
    for (int ix = 0; ix < (offset_x == 0.0 ? 1 : 2); ++ix) {
      for (int iy = 0; iy < (offset_y == 0.0 ? 1 : 2); ++iy) {
        const double cell_x = x + ix * offset_x;
        const double cell_y = y + iy * offset_y;
        double unused_x, unused_y;
        if (!map.map_.tryGetCellCenter(cell_x, cell_y, unused_x, unused_y)) {
          continue;
        }
        double cost;
        if (!map.cellCost(cell_x, cell_y, cost)) {
          return false;
        }
        add(cost, 0.0);
      }
    }
    return true;
  }

  bool includePointMaximum(const PathCostmap & map, const geometry_msgs::msg::Point & point)
  {
    double center_x, center_y, cost;
    if (!isFinitePoint(point) || !map.cellCost(point.x, point.y, cost) ||
      !map.map_.tryGetCellCenter(point.x, point.y, center_x, center_y))
    {
      return false;
    }
    const double resolution = map.resolution();
    return includeCellMaximum(
      map, center_x, center_y, boundaryOffset(point.x, center_x, resolution),
      boundaryOffset(point.y, center_y, resolution));
  }
};

bool PathRisk::isNoWorseThan(const PathRisk & reference) const
{
  if (!std::isfinite(maximum_cost) || !std::isfinite(distance_weighted_average_cost) ||
    !std::isfinite(reference.maximum_cost) ||
    !std::isfinite(reference.distance_weighted_average_cost))
  {
    return false;
  }
  // Compare average terrain danger, not total exposure: a shorter path must not
  // buy permission to use more dangerous cells.
  // Collinear waypoint subdivision can change integration roundoff, not physical risk.
  const double roundoff = 16.0 * std::numeric_limits<double>::epsilon() *
    std::max(
    {1.0, std::abs(distance_weighted_average_cost),
      std::abs(reference.distance_weighted_average_cost)});
  return maximum_cost <= reference.maximum_cost &&
         distance_weighted_average_cost <= reference.distance_weighted_average_cost + roundoff;
}

bool PathCostmap::accumulateSegmentRisk(
  const geometry_msgs::msg::Point & from, const geometry_msgs::msg::Point & to,
  RiskAccumulator & risk) const
{
  if (!risk.includePointMaximum(*this, from) || !risk.includePointMaximum(*this, to)) {
    return false;
  }
  double first_x, first_y, last_x, last_y;
  if (!map_.tryGetCellCenter(from.x, from.y, first_x, first_y) ||
    !map_.tryGetCellCenter(to.x, to.y, last_x, last_y))
  {
    return false;
  }
  auto x = makeAxis(from.x, to.x, first_x, last_x, map_.resolution());
  auto y = makeAxis(from.y, to.y, first_y, last_y, map_.resolution());
  const std::int64_t crossing_limit = std::abs(x.remaining) + std::abs(y.remaining);
  const double length = std::hypot(to.x - from.x, to.y - from.y);
  const double boundary_x = from.x == to.x ? boundaryOffset(from.x, first_x, resolution()) : 0.0;
  const double boundary_y = from.y == to.y ? boundaryOffset(from.y, first_y, resolution()) : 0.0;
  double previous_crossing = 0.0;
  for (std::int64_t crossing = 0; crossing <= crossing_limit; ++crossing) {
    double cost;
    if (!cellCost(x.center, y.center, cost) ||
      ((boundary_x != 0.0 || boundary_y != 0.0) &&
      !risk.includeCellMaximum(*this, x.center, y.center, boundary_x, boundary_y)))
    {
      return false;
    }
    const bool last_cell = x.remaining == 0 && y.remaining == 0;
    const double next_crossing = last_cell ? 1.0 :
      std::clamp(std::min(x.nextCrossing(), y.nextCrossing()), previous_crossing, 1.0);
    risk.add(cost, (static_cast<long double>(next_crossing) - previous_crossing) * length);
    if (last_cell) {
      return true;
    }
    if (x.nextCrossing() == y.nextCrossing()) {
      // Corner-touching side cells affect maximum risk and collision validity,
      // but contribute no distance to the average.
      double x_side_cost, y_side_cost;
      if (!cellCost(x.center + x.step, y.center, x_side_cost) ||
        !cellCost(x.center, y.center + y.step, y_side_cost))
      {
        return false;
      }
      risk.add(x_side_cost, 0.0);
      risk.add(y_side_cost, 0.0);
      x.advance();
      y.advance();
    } else if (x.nextCrossing() < y.nextCrossing()) {
      x.advance();
    } else {
      y.advance();
    }
    previous_crossing = next_crossing;
  }
  return false;
}

std::optional<PathRisk> PathCostmap::evaluateRisk(const nav_msgs::msg::Path & path) const
{
  if (path.poses.empty()) {
    return std::nullopt;
  }
  RiskAccumulator risk;
  auto previous = path.poses.front().pose.position;
  for (const auto & pose : path.poses) {
    if (!accumulateSegmentRisk(previous, pose.pose.position, risk)) {
      return std::nullopt;
    }
    previous = pose.pose.position;
  }
  if (!std::isfinite(risk.weighted_cost) || !std::isfinite(risk.distance)) {
    return std::nullopt;
  }
  double average;
  if (risk.distance > 0.0) {
    average = static_cast<double>(risk.weighted_cost / risk.distance);
  } else if (!cellCost(previous.x, previous.y, average)) {
    return std::nullopt;
  }
  return PathRisk{risk.maximum_cost, average};
}

bool PathCostmap::isRiskTraversable(const PathRisk & risk) const
{
  return std::isfinite(risk.maximum_cost) &&
         std::isfinite(risk.distance_weighted_average_cost) && risk.maximum_cost < lethal_cost_;
}

bool PathCostmap::isPathAcceptable(
  const nav_msgs::msg::Path & candidate, const nav_msgs::msg::Path & reference) const
{
  const auto candidate_risk = evaluateRisk(candidate);
  if (!candidate_risk || !isRiskTraversable(*candidate_risk)) {
    return false;
  }
  const auto reference_risk = evaluateRisk(reference);
  return reference_risk && candidate_risk->isNoWorseThan(*reference_risk);
}
}  // namespace urc_path_planning
