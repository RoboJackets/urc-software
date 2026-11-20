#include "urc_localization/ground_truth.hpp"

#include <algorithm>
#include <cmath>
#include <functional>
#include <stdexcept>
#include <utility>
#include <tf2/LinearMath/Matrix3x3.h>
#include <tf2/LinearMath/Quaternion.h>

namespace urc_localization
{
namespace
{

bool isFinite(const geometry_msgs::msg::TransformStamped & transform)
{
  const auto & p = transform.transform.translation;
  const auto & q = transform.transform.rotation;
  return std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z) &&
         std::isfinite(q.x) && std::isfinite(q.y) && std::isfinite(q.z) && std::isfinite(q.w);
}

}  // namespace

GroundTruth::GroundTruth(const rclcpp::NodeOptions & options)
: rclcpp::Node("ground_truth", options)
{
  const auto tf_topic = declare_parameter<std::string>("tf_topic", "/ground_truth_pose");
  const auto odom_topic = declare_parameter<std::string>("odom_topic", "/ground_truth/odom");
  target_child_frame_ = declare_parameter<std::string>("target_child_frame", "walli");
  odom_frame_id_ = declare_parameter<std::string>("odom_frame_id", "map");
  base_frame_id_ = declare_parameter<std::string>("base_frame_id", "walli");
  world_frame_id_ = declare_parameter<std::string>("world_frame_id", "world");
  tf_base_frame_id_ = declare_parameter<std::string>("tf_base_frame_id", "base_link");
  const auto publish_tf = declare_parameter<bool>("publish_tf", false);
  if (target_child_frame_.empty() || odom_frame_id_.empty() || base_frame_id_.empty() ||
    world_frame_id_.empty() || tf_base_frame_id_.empty() || world_frame_id_ == tf_base_frame_id_)
  {
    throw std::invalid_argument("Ground-truth frame names must be nonempty and TF frames distinct");
  }

  odom_publisher_ = create_publisher<nav_msgs::msg::Odometry>(
    odom_topic,
    rclcpp::SystemDefaultsQoS());
  if (publish_tf) {
    tf_broadcaster_ = std::make_unique<tf2_ros::TransformBroadcaster>(*this);
  }
  tf_subscription_ = create_subscription<tf2_msgs::msg::TFMessage>(
    tf_topic, rclcpp::SensorDataQoS(),
    std::bind(&GroundTruth::handleTransforms, this, std::placeholders::_1));
}

void GroundTruth::handleTransforms(const tf2_msgs::msg::TFMessage::SharedPtr msg)
{
  const auto matching_target = std::find_if(
    msg->transforms.begin(), msg->transforms.end(),
    [this](const geometry_msgs::msg::TransformStamped & transform) {
      return transform.child_frame_id == target_child_frame_;
    });
  if (matching_target == msg->transforms.end()) {
    RCLCPP_WARN_THROTTLE(
      get_logger(), *get_clock(), 5000, "No ground-truth pose for model '%s'",
      target_child_frame_.c_str());
    return;
  }

  auto target = *matching_target;
  // Gazebo's Pose_V bridge can omit timestamps on individual transforms.
  if (target.header.stamp.sec == 0 && target.header.stamp.nanosec == 0) {
    target.header.stamp = now();
    if (target.header.stamp.sec == 0 && target.header.stamp.nanosec == 0) {
      return;
    }
  }
  auto & rotation = target.transform.rotation;
  tf2::Quaternion quaternion(rotation.x, rotation.y, rotation.z, rotation.w);
  constexpr double kMinQuaternionNormSquared = 1e-12;
  if (!isFinite(target) || !std::isfinite(quaternion.length2()) ||
    quaternion.length2() < kMinQuaternionNormSquared)
  {
    RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 5000, "Invalid ground-truth pose ignored");
    return;
  }
  quaternion.normalize();
  rotation.x = quaternion.x();
  rotation.y = quaternion.y();
  rotation.z = quaternion.z();
  rotation.w = quaternion.w();

  publishOdometry(target);
  if (tf_broadcaster_) {
    target.header.frame_id = world_frame_id_;
    target.child_frame_id = tf_base_frame_id_;
    tf_broadcaster_->sendTransform(target);
  }
}

void GroundTruth::publishOdometry(const geometry_msgs::msg::TransformStamped & transform) const
{
  const auto & rotation = transform.transform.rotation;
  const tf2::Quaternion quaternion(rotation.x, rotation.y, rotation.z, rotation.w);
  double roll = 0.0;
  double pitch = 0.0;
  double yaw = 0.0;
  tf2::Matrix3x3(quaternion).getRPY(roll, pitch, yaw);
  tf2::Quaternion planar_rotation;
  planar_rotation.setRPY(0.0, 0.0, yaw);

  nav_msgs::msg::Odometry odometry;
  odometry.header = transform.header;
  odometry.header.frame_id = odom_frame_id_;
  odometry.child_frame_id = base_frame_id_;
  auto & pose = odometry.pose.pose;
  pose.position.x = transform.transform.translation.x;
  pose.position.y = transform.transform.translation.y;
  pose.position.z = 0.0;
  pose.orientation.x = planar_rotation.x();
  pose.orientation.y = planar_rotation.y();
  pose.orientation.z = planar_rotation.z();
  pose.orientation.w = planar_rotation.w();
  odom_publisher_->publish(std::move(odometry));
}

}  // namespace urc_localization

#include "rclcpp_components/register_node_macro.hpp"
RCLCPP_COMPONENTS_REGISTER_NODE(urc_localization::GroundTruth)
