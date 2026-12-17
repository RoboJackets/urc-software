cmake_minimum_required(VERSION 3.5)
project(urc_path_planning)

include(../cmake/default_settings.cmake)

# find dependencies
find_package(ament_cmake REQUIRED)
find_package(urc_nav_common REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rclcpp_components REQUIRED)
find_package(urc_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(grid_map_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(diagnostic_updater REQUIRED)
find_package(OpenCV 4 REQUIRED)
find_package(cv_bridge REQUIRED)
find_package(image_transport REQUIRED)
find_package(tf2 REQUIRED)
find_package(tf2_geometry_msgs REQUIRED)


include_directories(
  include
)

# Library creation
add_library(${PROJECT_NAME} SHARED
  src/planner_server.cpp
  src/planner_smoothing.cpp
  src/smoothing_pipeline.cpp
  src/astar.cpp
  src/path_costmap.cpp
  src/path_costmap_risk.cpp
  src/gradient_descent_smoother.cpp
  src/control_descent.cpp
  src/bspline_curve.cpp
  src/spline_objective.cpp
  src/spline_penalties.cpp
  src/spline_repair.cpp
  src/spline_repair_objective.cpp
  src/bspline_smoother.cpp
)

set(dependencies
  rclcpp
  rclcpp_components
  urc_nav_common
  urc_msgs
  std_msgs
  geometry_msgs
  grid_map_msgs
  sensor_msgs
  diagnostic_updater
  cv_bridge
  image_transport
  OpenCV
  tf2
  tf2_geometry_msgs
  nav_msgs
)

ament_target_dependencies(${PROJECT_NAME}
  ${dependencies}
)

rclcpp_components_register_node(
  ${PROJECT_NAME}
  PLUGIN "planner_server::PlannerServer"
  EXECUTABLE ${PROJECT_NAME}_PlannerServer
)

# Install launch and config files.
install(
  DIRECTORY
  config
  launch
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
ament_export_dependencies(${dependencies})

ament_package()
