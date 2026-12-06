# YOLO detection and object localization: engineering guide

This guide explains what the YOLO pipeline knows, how that information moves
through ROS, and where to investigate when its outputs are wrong. Read it before
changing a model, camera, coordinate frame, or connection to arm control.

The current system has two separate estimates:

- **Detection:** an image contains a class of object inside a pixel rectangle.
- **Localization:** depth and calibration place the center of that rectangle at
  a 3D point in a chosen reference frame.

Neither estimate is a grasp pose, a tracked object identity, or a motion command.
The ordinary rover launch starts the camera infrastructure, but does not start
this YOLO detector or the detection localizer automatically. The ArUco detector
in rover bringup is a different node and algorithm.

## 1. System boundaries and data flow

```mermaid
flowchart LR
    Camera["RGB-D camera / Gazebo bridge"] -->|"RGB Image"| Detector["yolo_detector: Python + ONNX Runtime"]
    Detector -->|"DetectionBoundingBox: pixels, class, confidence"| Localizer["detection_localizer: C++"]
    Detector -->|"annotated RGB Image"| Debug["Image viewer, when subscribed"]
    Camera -->|"depth Image + CameraInfo"| Localizer
    TF["TF: optical camera to target frame"] --> Localizer
    Localizer -->|"PointStamped in map by default"| Point["/yolo/object_point"]
    Point -.->|"selection and grasp-pose logic still required"| Consumer["Future mission / grasp integration"]
```

The dashed edge is an integration boundary, not existing automatic behavior.
There is no built-in `/yolo/object_point -> /grasp/point` connection. In
particular, receiving a YOLO point does not move the arm.

Terrain mapping is another pipeline in this package. Its `/costmap` output and
traversability filters are not produced by YOLO. See the package
[README](README.md) for that navigation contract.

## 2. Packages, nodes, and responsibilities

| Owner | Runtime identity / entry point | Responsibility |
| --- | --- | --- |
| `urc_perception` | `yolo_detector`, executable `yolo_detector.py` | Convert RGB images to model input; run inference; decode boxes; apply thresholds/NMS; publish boxes and optional debug images. |
| `urc_perception` | `detection_localizer`, executable `urc_perception_DetectionLocalizer` | Pair each box with nearby depth, estimate optical-frame XYZ, transform into the target frame. Also registered as component `urc_perception::DetectionLocalizer`. |
| `urc_msgs` | `DetectionBoundingBox` interface | Defines the stamped image-space detection contract. |
| `urc_bringup` / `urc_hw_description` | Camera bridge and rover sensor model | Define which images, calibration, depth encodings, and optical frames actually exist. |
| `urc_slam` or another localization source | TF provider | Supply the moving relationship between rover and target frame. The detector/localizer do not estimate rover pose. |

The detector and localizer are separate because recognition and geometry fail
for different reasons. A detector can be evaluated against saved images without
SLAM. Projection can be evaluated using known boxes and depth without a neural
network. Keeping this boundary lets us replace a model without rewriting TF
logic or robot control.

### Composition is explicit

[`launch/yolo_detector.launch.py`](launch/yolo_detector.launch.py) starts only
the detector. It loads [`config/yolo_detector.yaml`](config/yolo_detector.yaml),
resolves a model from the installed package, and applies launch overrides.
The default model is `best.onnx`; `model.onnx` is also in the repository.
Filenames do not establish accuracy, training classes, or suitability for a task.

For a simulation session, the component entry points are:

```bash
ros2 launch urc_perception yolo_detector.launch.py use_sim_time:=true
ros2 run urc_perception urc_perception_DetectionLocalizer --ros-args \
  -p use_sim_time:=true -p target_frame:=map
```

These commands do not create a camera, depth source, or `map` TF. They expose two
independent parts of the design so each can be inspected before connecting them.
The detector launch defaults `use_sim_time` to **false**, unlike the arm keyboard
and grasp coordinator; select clocks deliberately in a combined system.

ONNX Runtime is a Python runtime dependency imported by the detector. It is not
currently declared in `package.xml`. A successful C++/colcon build does not prove
that `import onnxruntime` works in the Python environment used by `ros2 run`.
The CUDA option also requires a compatible Runtime build and CUDA libraries.

## 3. ROS input and output contracts

Names below are defaults. Topics are parameters, so inspect the live node rather
than assuming every launch uses these names.

| Topic | Type | Direction / meaning |
| --- | --- | --- |
| `/camera/image_raw` | `sensor_msgs/msg/Image` | Detector input; converted to OpenCV BGR for preprocessing. Header is preserved in detection outputs. |
| `/yolo/detections` | `urc_msgs/msg/DetectionBoundingBox` | Detector output; **one message per retained box**, not an array or one message per image. |
| `/yolo/image_debug` | `sensor_msgs/msg/Image` | Annotated BGR image with boxes/class/confidence. Rendering happens only if enabled and a subscriber exists. |
| `/camera/camera_info` | `sensor_msgs/msg/CameraInfo` | Localizer calibration input; uses `K` entries `fx`, `fy`, `cx`, `cy`. |
| `/camera/depth_image` | `sensor_msgs/msg/Image` | Localizer input; must be registered to the RGB image's pixels. |
| `/yolo/object_point` | `geometry_msgs/msg/PointStamped` | Localizer output; one estimated point per successfully localized box, in `target_frame` (`map` by default). |
| `/tf`, `/tf_static` | TF interfaces | Camera-to-target transform history for the image observation time. |

The bounding-box schema is in
[`DetectionBoundingBox.msg`](../urc_msgs/msg/DetectionBoundingBox.msg):

| Field | Interpretation |
| --- | --- |
| `header` | Original RGB header: observation timestamp and camera frame. It is not the inference completion time. |
| `class_name`, `confidence` | Class label from model metadata and selected class score. Confidence is not a calibrated measure of 3D point error. |
| `image_width`, `image_height` | Original image dimensions, used to reject mismatched depth images. |
| `x_min`, `y_min`, `x_max`, `y_max` | Rounded rectangle corners in original-image pixels after undoing preprocessing. They are not meters or coordinates in the network's padded input image. |

An image with no accepted detections produces **no bounding-box messages**. There
is no explicit empty-frame message, object-disappeared event, detection ID, or
end-of-frame marker. Silence can mean no objects, filtering, missing images, or
node failure. A subscriber must use camera health and timestamps to distinguish
those cases; it must not retain a detection indefinitely as if it were current.

The 3D `PointStamped` output loses the box's class, confidence, rectangle, and any
identity beyond its header. With several objects, do not assume a separate box
subscriber can reliably recover associations by message order. A production
consumer needs a labeled, stamped association contract.

### QoS and what queues imply

The detector's RGB subscription is best effort with depth **1**. It prefers a
recent frame over a growing queue of old work. Inference is synchronous inside
`on_image`; the queue cannot interrupt inference already in progress.
Detection publishing uses depth 10; debug publishing uses depth 1. The localizer
uses sensor-data QoS for depth/calibration and depth 10 for detection messages
and output points.

This is a latency-oriented design, not a promise to process every camera frame.
When a topic looks silent, `ros2 topic info -v TOPIC` can distinguish a publisher
that exists from a subscription whose reliability settings cannot match it.

## 4. How a network prediction becomes an image-space box

The implementation is in [`scripts/yolo_detector.py`](scripts/yolo_detector.py).

### Preserve geometry with letterboxing

Given an image of size `W x H` and a fixed network size `Wi x Hi`, use:

```text
scale = min(Wi / W, Hi / H)
resized_width  = round(W * scale)
resized_height = round(H * scale)
pad_x = floor((Wi - resized_width) / 2)
pad_y = floor((Hi - resized_height) / 2)
```

The resized image is placed on a canvas whose padding value is 114. The code
converts BGR to RGB, scales pixels to `[0, 1]`, and creates a contiguous
`float32` tensor in batch/channel/height/width order (`NCHW`).

Letterboxing preserves aspect ratio. Stretching a wide image to a square would
change object proportions and, more importantly, the mapping from network
coordinates back to camera pixels. The decoder removes the same padding and
scale before clipping boxes to the original image.

### Model/export assumptions are part of the interface

The node reads the first input and first inference output. It requires fixed
integer input height and width. The decoder expects an output such as
`[1, 4 + number_of_classes, candidates]` or its candidate-major transpose.
Each candidate contains pixel-space center X/Y, width/height, then class scores.
It chooses the highest-scoring class for that candidate.

This is not a universal ONNX/YOLO decoder. An export with a separate objectness
column, normalized coordinates, already-applied NMS, segmentation outputs, or a
different tensor layout needs a matching decoder. Loading the file successfully
only establishes that the runtime can execute it, not that our interpretation
of its outputs is correct. The transpose heuristic assumes ordinary detection
head dimensions; inspect shapes when replacing the model.

Class labels are read from ONNX metadata key `names`, expected to be a mapping
from integer IDs to strings. Without metadata the node publishes numeric class
IDs as strings. A consumer filtering for a text label will then see a semantic
mismatch even if the drawn boxes are geometrically correct.

### Confidence and overlap answer different questions

First, remove candidates below `confidence_threshold` (default **0.25**). Then
non-maximum suppression removes overlapping duplicates using `iou_threshold`
(default **0.45**). IoU is intersection area divided by union area. The code
uses class-dependent coordinate offsets before OpenCV NMS, so different classes
do not suppress each other simply because their boxes overlap. At most
`max_detections` (**100**) are returned.

Lower confidence admits more uncertain candidates; changing IoU changes duplicate
suppression. Neither change corrects bad calibration, wrong class metadata,
wrong preprocessing, or an incompatible export.

## 5. How a box becomes a 3D estimate

The ROS orchestration is in
[`detection_localizer.cpp`](src/detection_localizer.cpp); projection algorithms
are in [`detection_projection.cpp`](src/detection_projection.cpp).

### Match measurement time, not arrival order

Inference finishes after the image was captured. Meanwhile, newer depth frames
can arrive. The localizer stores up to `depth_buffer_size` (**10**) depth images
and picks the nearest timestamp to the detection's **original image timestamp**.
The gap must be at most `max_depth_stamp_gap_s` (**0.05 s**).

A bigger buffer retains older candidate frames without relaxing the allowed
measurement-time mismatch. Increasing the timestamp gap instead accepts more
motion error. For example, a moving camera can place a box over a different
surface in a depth image taken later. Choose buffer length from measured
inference latency and depth rate, then choose stamp tolerance from scene motion
and synchronization quality.

There is no waiting queue for an unlocalizable detection. If matching depth is
not present when the detection callback runs, that detection is dropped.
The latest accepted CameraInfo is cached; it is not synchronized per detection.
The current guard rejects non-positive focal lengths but does not comprehensively
validate calibration or registration. Calibration changes therefore need an
explicit operational policy.

### Depth must describe the same rays

Equal image sizes are checked, but equal sizes do **not** prove that depth is
registered to color. Depth from a separate physical camera must be reprojected
into the RGB pixel grid upstream. Intrinsics must match the RGB/registered-depth
resolution and optical geometry. The current model uses a pinhole camera and
`K`; it does not undistort raw images or apply distortion coefficients.

Supported depth encodings:

- `16UC1`: interpreted as millimeters, multiplied by `0.001`.
- `32FC1`: interpreted directly as meters.

Within the box, sample the central `box_core_fraction` (**0.5**) of its width
and height. Thus the default samples approximately **one quarter of its area**,
not half. Ignore non-finite and non-positive values and select the middle valid
sample using `nth_element`. An empty valid sample set produces no point.

The central median reduces boundary/background contamination and isolated depth
outliers. It still fails when the center is a hole, reflective surface, occluder,
or background. It estimates a visible surface depth, not the object's geometric
center or a free-space grasp center. Large or hollow objects often need a mask,
multiple samples, or task-specific geometry.

### Pinhole projection and optical axes

For box center `(u, v)` and optical-axis depth `Z`:

```text
X = (u - cx) * Z / fx
Y = (v - cy) * Z / fy
camera_point = [X, Y, Z]
```

Camera optical axes are **X right, Y down, Z forward**. `Z` is not radial distance
from the camera center. The localizer assigns the detection's image header to
this point, so that header must name the correct **optical frame**, not an
arbitrary mounting link with different axes. A valid TF chain cannot repair
coordinates that were calculated under the wrong axis convention.

The point is transformed at its observation timestamp into `target_frame`, with
`transform_timeout_s` (**0.05 s**) as a bounded wait. This allows a small delay
in SLAM TF availability. It is not permission to silently use the latest pose
for an old image. A larger timeout can block detection processing longer; profile
and inspect TF latency before increasing it.

## 6. Frames and the navigation/arm boundary

With SLAM, a typical path is:

```text
map -> base_link -> camera_link -> camera_optical_frame
```

`map` is navigation's start-relative frame. Gazebo `world` is an absolute
simulation frame; the two are not interchangeable. Ground-truth odometry with a
`map` label does not itself establish a TF connection. In the current merged
bringup, ground-truth TF defaults off so SLAM can own `map -> base_link`.

The default arm camera is RGB-only, with separate `/arm_camera/*` topics and
`arm_camera_optical_frame`. Remapping only the detector's image input to that
camera does **not** make rover-camera depth/calibration valid for it. The 3D
pipeline needs aligned depth and calibration from that same viewpoint, or a
deliberate multi-camera registration system.

For grasping, a future bridge must choose an object, preserve its class and
observation time, reject stale observations, estimate a grasp position and
orientation, transform into a frame the arm coordinator can use, and manage
request/cancellation/result semantics. Publishing every raw detection point as
a grasp request would create repeated, ambiguous commands. See the
[arm engineering guide](../urc_armcontrol/read.md) before adding that connection.

## 7. Debug by the first boundary whose contract fails

| Observation | Evidence to inspect first | Engineering interpretation / next decision |
| --- | --- | --- |
| Node never appears | Process stderr; Python imports; resolved model path; installed executable | Resolve packaging/runtime dependencies before changing thresholds. The direct script's relative model-path default depends on the working directory; prefer the launch-resolved path. |
| Detector starts but publishes no boxes | RGB rate/encoding, runtime output shape, metadata, confidence threshold; subscribe to debug image | No boxes alone cannot distinguish no object from incompatible decoding. Test a known positive image. |
| Boxes are stretched or offset | Letterbox scale/padding and original dimensions in the message | Suspect coordinate conversion, not TF; TF is not used to draw boxes. |
| Labels are wrong or numeric | Model metadata and actual training class list | A model export/label contract issue, not a camera calibration issue. |
| Debug image is absent | `publish_debug`, image-viewer QoS, subscription count, RGB input | Debug drawing is subscriber-gated. Lack of an image is not proof that inference stopped. |
| Boxes exist but no 3D points | Localizer process, CameraInfo, depth rate, image stamps, buffer size | Verify the separate localizer is running and has a matching observation. |
| “No depth frame near detection stamp” | RGB/depth stamps and detector latency versus retained history | Fix synchronization/history first; do not simply accept unrelated frames. |
| Image dimensions mismatch | Registered-depth topic and calibration resolution | Match the camera stream; resizing pixels alone does not register depth. |
| No valid median depth | Inspect core depth values and encoding/unit conversion | Surface/registration issues can remain even when the debug box looks right. |
| TF exception / no target point | Detection frame ID and transform availability at the image timestamp | Distinguish a missing frame from TF arriving late, or an observation older than TF history. |
| Correct-looking point, wrong distance | Depth units, optical versus mount frame, `K`, actual alignment | A factor of 1000 suggests units; systematic rotation suggests frame axes. |
| Point looks right, arm rejects it | Class/point selection, point age/frame, arm coordinator and ownership | Detection success is upstream of robot feasibility and control readiness. |

Useful probes correspond to those boundaries:

```bash
ros2 node info /yolo_detector
ros2 topic info -v /camera/image_raw
ros2 topic hz /camera/image_raw
ros2 topic echo /yolo/detections --once
ros2 topic info -v /camera/depth_image
ros2 topic echo /camera/camera_info --once
ros2 node info /detection_localizer
ros2 topic echo /yolo/object_point --once
ros2 run tf2_ros tf2_echo map camera_optical_frame --ros-args -p use_sim_time:=true
```

`tf2_echo` demonstrates a current connection, not necessarily historical TF at
the image timestamp. An indefinitely waiting `echo --once` is not a negative
result: this pipeline intentionally omits outputs for rejected observations.
Use a recorded known-positive scene to make an experiment conclusive.

## 8. Tuning, performance, and responsible changes

| Change | Expected tradeoff | What to measure |
| --- | --- | --- |
| Different model / input size | Accuracy/recall versus compute and decoder compatibility | Export shape, classes, known-positive/negative scenes, inference latency. |
| CUDA provider | May accelerate inference if supported; preprocessing and ROS work remain | Actual `session.get_providers()`/startup log, end-to-end latency, device memory. Requesting CUDA does not prove it is active. |
| Debug subscriber | Enables image copy, annotation, and extra publication | Compare latency/CPU with and without a viewer attached. |
| Larger depth buffer | More history and memory; no change to 50 ms matching limit | Worst-case inference delay, dropped/localized box counts, memory. |
| Larger box core | More samples, potentially more background | Point error and valid-depth fraction on actual object geometry. |
| Longer TF wait | Fewer late-transform drops, more callback blocking | TF arrival lag, detection processing delay, executor responsiveness. |

There is no tracker, temporal confirmation, uncertainty covariance, model-health
heartbeat, automatic model warm-up/benchmark, or end-to-end detector-to-arm action
in this pipeline. Add those responsibilities explicitly if a mission needs them.
Do not present a high neural-network score as proof that a robot can safely
reach or grip the estimated point.

## 9. Where changes belong and how to validate them

| Responsibility | Source of truth |
| --- | --- |
| Input conversion, letterbox, output layout, NMS, box/debug publishing | [`scripts/yolo_detector.py`](scripts/yolo_detector.py) |
| Detector operational defaults | [`config/yolo_detector.yaml`](config/yolo_detector.yaml) |
| Model selection, explicit parameter precedence, installed paths | [`launch/yolo_detector.launch.py`](launch/yolo_detector.launch.py) |
| Depth history, message validation, TF lookup, ROS I/O | [`src/detection_localizer.cpp`](src/detection_localizer.cpp) |
| Median depth and deprojection mathematics | [`src/detection_projection.cpp`](src/detection_projection.cpp) and its [header](include/urc_perception/detection_projection.hpp) |
| Executables/components, model/script installation, dependencies | [`CMakeLists.txt`](CMakeLists.txt), [`package.xml`](package.xml) |
| Bounding-box interface | [`DetectionBoundingBox.msg`](../urc_msgs/msg/DetectionBoundingBox.msg) |
| Rover/arm camera bridge definitions | [`sim_config.yaml`](../urc_bringup/config/sim_config.yaml), [`arm_camera_bridge.yaml`](../urc_bringup/config/arm_camera_bridge.yaml) |

For a model/decoder change, first use a fixed image and verify box coordinates,
class labels, and empty detections. For projection, use known `K`, a constant-depth
image, and a known TF: the principal point should project to `(0, 0, Z)` and a
known rigid transform should produce the expected target coordinates. Then test
misaligned sizes, invalid depth, old stamps, missing TF, and multiple objects.
Only after those boundaries work should you evaluate moving-camera latency or
connect a selected observation to arm motion.

This guide is based on source behavior. The model files' metadata, class lists,
accuracy, and inference speed were not verified while writing it because ONNX
Runtime was unavailable in the documentation shell. Inspect those on the actual
runtime before making model-specific design claims.
