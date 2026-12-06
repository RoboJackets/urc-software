cmake_minimum_required(VERSION 3.5)
project(urc_perception)

include(../cmake/default_settings.cmake)

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rclcpp_components REQUIRED)
find_package(std_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(urc_msgs REQUIRED)
find_package(tf2 REQUIRED)
find_package(tf2_ros REQUIRED)
find_package(tf2_sensor_msgs REQUIRED)
find_package(tf2_geometry_msgs REQUIRED)
find_package(pcl_conversions REQUIRED)
cmake_policy(SET CMP0074 NEW)
find_package(PCL 1.10 REQUIRED)
find_package(grid_map_core REQUIRED)
find_package(grid_map_ros REQUIRED)
find_package(grid_map_msgs REQUIRED)
find_package(grid_map_visualization REQUIRED)
find_package(grid_map_pcl REQUIRED)
find_package(grid_map_cv REQUIRED)
find_package(Eigen3 REQUIRED)
find_package(filters REQUIRED)
find_package(pluginlib REQUIRED)
find_package(OpenCV REQUIRED COMPONENTS core)
find_package(cv_bridge REQUIRED)
find_package(tf2_ros REQUIRED)
find_package(urc_msgs REQUIRED)

add_library(detection_localizer SHARED
  src/detection_projection.cpp
  src/detection_localizer.cpp
)
target_include_directories(detection_localizer PUBLIC include)
ament_target_dependencies(detection_localizer
  rclcpp
  rclcpp_components
  sensor_msgs
  geometry_msgs
  tf2
  tf2_ros
  tf2_geometry_msgs
  cv_bridge
  urc_msgs
)
target_link_libraries(detection_localizer ${OpenCV_LIBS})

rclcpp_components_register_node(
  detection_localizer
  PLUGIN "urc_perception::DetectionLocalizer"
  EXECUTABLE ${PROJECT_NAME}_DetectionLocalizer
)

install(TARGETS detection_localizer
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION lib/${PROJECT_NAME}
)


add_compile_options(-Wno-enum-constexpr-conversion)

include_directories(
  include
  ${PCL_INCLUDE_DIRS}
  ${filters_INCLUDE_DIRS}
)

link_directories(${PCL_LIBRARY_DIRS})
add_definitions(${PCL_DEFINITIONS})

# Library creation
add_library(${PROJECT_NAME} SHARED
  src/traversability_mapping.cpp
)

add_library(urc_perception_filters SHARED
  src/footprint_inflation_filter.cpp
  src/traversability_cost_filter.cpp
)

target_link_libraries(${PROJECT_NAME}
  ${PCL_LIBRARIES}
)

set(dependencies
  rclcpp
  rclcpp_components
  std_msgs
  sensor_msgs
  geometry_msgs
  tf2
  tf2_sensor_msgs
  tf2_geometry_msgs
  nav_msgs
  pcl_conversions
  grid_map_core
  grid_map_ros
  grid_map_msgs
  grid_map_visualization
  grid_map_pcl
  grid_map_cv
  filters
  pluginlib
)

add_executable(spiral_search_server
  src/spiral_search_server.cpp
  src/spiral_search.cpp
  src/traversability_router.cpp
)

ament_target_dependencies(${PROJECT_NAME}
  ${dependencies}
)

ament_target_dependencies(urc_perception_filters
  ${dependencies}
)

ament_target_dependencies(spiral_search_server
  ${dependencies}
  tf2_ros
  urc_msgs
)

rclcpp_components_register_node(
  ${PROJECT_NAME}
  PLUGIN "urc_perception::TraversabilityMapping"
  EXECUTABLE ${PROJECT_NAME}_TraversabilityMapping
)

install(
  TARGETS urc_perception_filters
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin
)

# Install spiral search executable
install(
  TARGETS spiral_search_server
  DESTINATION lib/${PROJECT_NAME}
)

# Install launch files.
install(
  DIRECTORY config docs launch
  DESTINATION share/${PROJECT_NAME}/
)

install(
  DIRECTORY include/
  DESTINATION include
)

install(
  PROGRAMS src/follow_gesture_recognition_node.py
  DESTINATION lib/${PROJECT_NAME}
  RENAME follow_gesture_recognition
)

install(
  FILES
    src/follow_gesture_action_messages.py
    src/follow_gesture_classifier.py
    src/follow_gesture_node_config.py
    src/follow_gesture_recognition.py
    src/latest_image_buffer.py
    src/pose_estimation.py
    src/yolo_pose_estimator.py
  DESTINATION lib/${PROJECT_NAME}
)

install(
  FILES filter_plugins.xml requirements.txt
  DESTINATION share/${PROJECT_NAME}
)

install(PROGRAMS
  scripts/aruco_detector.py
  scripts/yolo_detector.py
  DESTINATION lib/${PROJECT_NAME}
)

# Install library
install(TARGETS
  ${PROJECT_NAME}
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION lib/${PROJECT_NAME}
)

install(
  DIRECTORY config launch models
  DESTINATION share/${PROJECT_NAME}/
)




if(BUILD_TESTING)
  find_package(ament_lint_auto REQUIRED)
  # the following line skips the linter which checks for copyrights
  # comment the line when a copyright and license is added to all source files
  set(ament_cmake_copyright_FOUND TRUE)
  # the following line skips cpplint (only works in a git repo)
  # comment the line when this package is in a git repo and when
  # a copyright and license is added to all source files
  set(ament_cmake_cpplint_FOUND TRUE)
  ament_lint_auto_find_test_dependencies()
endif()

ament_export_include_directories(include)
ament_export_libraries(urc_perception_filters)
ament_export_dependencies(${dependencies})
pluginlib_export_plugin_description_file(filters filter_plugins.xml)

ament_package()
