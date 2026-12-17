#ifndef URC_PATH_PLANNING__PATH_GEOMETRY_HPP_
#define URC_PATH_PLANNING__PATH_GEOMETRY_HPP_

#include <cmath>

#include <geometry_msgs/msg/point.hpp>

namespace urc_path_planning
{
inline bool isFinitePoint(const geometry_msgs::msg::Point & point)
{
  return std::isfinite(point.x) && std::isfinite(point.y) && std::isfinite(point.z);
}

inline double pointDistance(
  const geometry_msgs::msg::Point & a,
  const geometry_msgs::msg::Point & b)
{
  return std::hypot(std::hypot(a.x - b.x, a.y - b.y), a.z - b.z);
}
}  // namespace urc_path_planning

#endif  // URC_PATH_PLANNING__PATH_GEOMETRY_HPP_
