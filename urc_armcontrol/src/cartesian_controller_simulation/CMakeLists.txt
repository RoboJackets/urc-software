cmake_minimum_required(VERSION 3.10)
project(cartesian_controller_simulation)

find_package(ament_cmake REQUIRED)

install(
  DIRECTORY config etc urdf meshes
  DESTINATION share/${PROJECT_NAME}
)

install(PROGRAMS scripts/gripper_telemetry.py
  DESTINATION lib/${PROJECT_NAME}
)

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_pytest_test(arm_joint_limits test/test_joint_limits.py)
endif()

ament_package()
