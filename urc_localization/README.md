# URC Localization

`urc_localization` prepares sensor data and estimates rover pose. It combines
package-specific ROS 2 components with the `robot_localization` EKF and NavSat
nodes.

## Localization pipeline

[`launch/ekf.launch.py`](launch/ekf.launch.py) starts three nodes:

1. A local EKF fuses `/odom` and `/imu/fused`, publishes
   `/odometry/filtered`, and owns `odom -> base_link`.
2. `navsat_transform_node` combines `/gps/covariances`, `/imu/fused`, and the
   global estimate to publish `/odometry/gps`.
3. A global EKF fuses GPS position with the local estimate, publishes
   `/odometry/filtered_global`, and owns `map -> odom`.

The filter inputs, frames, fused state variables, and noise settings are defined
in [`config/ekf_redemption.yaml`](config/ekf_redemption.yaml).

## Package components

| Executable | Responsibility |
| --- | --- |
| `urc_localization_CovariancesOnImu` | Restamps IMU data and assigns the covariance and `imu_link` frame expected by the filters |
| `urc_localization_CovariancesOnGps` | Restamps GPS fixes and assigns the covariance and `gps_link` frame expected by NavSat |
| `urc_localization_GroundTruth` | Publishes planar ground-truth odometry and optional full 3D world TF |
| `urc_localization_GpsImuLocalizer` | Provides a simpler GPS/IMU map-pose estimator outside the EKF pipeline |

These executables are also registered as composable ROS 2 components. Topic
names are parameters; inspect the component source or use `ros2 param describe`
for the complete interface.

## Usage

The full simulation launch starts the covariance adapters and ground-truth adapter:

```bash
ros2 launch urc_bringup sim.launch.py
```

In simulation, `config/ground_truth.yaml` enables a full 3D `world -> base_link`
transform from the bridged Gazebo `walli` model pose, preserving height, roll,
and pitch. Source timestamps are preserved when present; unstamped Gazebo
transforms use the node's simulation clock so TF can combine them with joint TF. The model is spawned from a URDF rooted at `base_link`,
so the model and base origins coincide. The existing planar `/ground_truth/odom`
output retains its `map`/`walli` labels and is separate from the world TF.
Messages without the target model or with invalid poses are ignored.

Only one source may own the rover base TF. Before switching to EKF localization,
disable ground-truth TF with `publish_tf:=false` in the ground-truth configuration;
the EKF pipeline is launched separately and is not started by `sim.launch.py`.

To start only the filter pipeline:

```bash
ros2 launch urc_localization ekf.launch.py
```

The standalone EKF launch expects its sensor topics to already be available.
Its current configuration enables simulation time, planar estimation, and fixed
sensor covariance assumptions; review those settings before physical-rover use.
