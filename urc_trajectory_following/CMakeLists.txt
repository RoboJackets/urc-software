cmake_minimum_required(VERSION 3.5)
project(urc_trajectory_following)

include(../cmake/default_settings.cmake)

# find dependencies
find_package(ament_cmake REQUIRED)
find_package(urc_nav_common REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rclcpp_action REQUIRED)
find_package(rclcpp_components REQUIRED)
find_package(urc_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(grid_map_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(diagnostic_updater REQUIRED)
find_package(tf2 REQUIRED)
find_package(tf2_geometry_msgs REQUIRED)
find_package(tf2_ros REQUIRED)
find_package(Eigen3 REQUIRED)
find_package(osqp_vendor REQUIRED)
find_package(osqp REQUIRED)

include_directories(
  include
)

# Library creation
add_library(${PROJECT_NAME} SHARED
  src/mpc/mpc_controller.cpp
  src/mpc/mpc_problem.cpp
  src/mpc/qp_solver.cpp
  src/mpc/reference_trajectory.cpp
  src/mpc/swerve_model.cpp
  src/pure_pursuit/pure_pursuit.cpp
  src/lqr/discrete_lqr.cpp
  src/lqr/path_geometry.cpp
  src/lqr/lqr_tracker.cpp
  src/trajectory_factory.cpp
  src/geometry_util.cpp
  src/follower_action_server.cpp
)

set(dependencies
  rclcpp
  rclcpp_action
  rclcpp_components
  urc_nav_common
  urc_msgs
  std_msgs
  grid_map_msgs
  sensor_msgs
  geometry_msgs
  diagnostic_updater
  tf2
  tf2_geometry_msgs
  tf2_ros
  nav_msgs
)

ament_target_dependencies(${PROJECT_NAME}
  ${dependencies}
)

target_link_libraries(${PROJECT_NAME}
  Eigen3::Eigen
  osqp::osqp
)

rclcpp_components_register_node(
  ${PROJECT_NAME}
  PLUGIN "follower_action_server::FollowerActionServer"
  EXECUTABLE ${PROJECT_NAME}_FollowerActionServer
)

# Install launch files.
install(
  DIRECTORY
  launch
  config
  DESTINATION share/${PROJECT_NAME}/
)

install(
  DIRECTORY include/
  DESTINATION include
)

# Install library
install(TARGETS
  ${PROJECT_NAME}
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION lib/${PROJECT_NAME}
)


if(BUILD_TESTING)
  find_package(ament_lint_auto REQUIRED)
  # the following line skips the copyright linker
  set(ament_cmake_copyright_FOUND TRUE)
  # the following line skips cpplint (only works in a git repo)
  set(ament_cmake_cpplint_FOUND TRUE)
  ament_lint_auto_find_test_dependencies()
endif()

ament_export_include_directories(include)

ament_export_libraries(${PROJECT_NAME})
ament_export_dependencies(${dependencies} Eigen3 osqp_vendor osqp)

ament_package()
