# Follow-gesture ONNX model

The validated `yolo26n-pose.onnx` is included at `models/yolo26n-pose.onnx`
in the repository checkout. No download or export is required to run it.

## Verify the bundled model

To verify the file, run from the repository root on Ubuntu:

```bash
printf '%s  %s\n' \
  f7db70cd50c69c9461f6b6b3c46dfc31959123d7bf113a396179052ac25e4ea0 \
  models/yolo26n-pose.onnx | sha256sum --check
```

Verification prints `models/yolo26n-pose.onnx: OK`. On macOS,
replace `sha256sum --check` with `shasum -a 256 --check`.

| Property | Validated artifact |
| --- | --- |
| Filename | `yolo26n-pose.onnx` |
| Size | 12,111,783 bytes |
| SHA-256 | `f7db70cd50c69c9461f6b6b3c46dfc31959123d7bf113a396179052ac25e4ea0` |
| Source checkpoint | `yolo26n-pose.pt` in commit `b8b74d970d254592ecf66b8305153375044bde0b` |
| Source checkpoint SHA-256 | `eb3bb8268828aeaf515cec23a4bfafd793944a86fe9af94ba7823609c14522a9` |

The bundled model matches the artifact in the source checkpoint's commit that
was used for the ONNX smoke test. The `.pt` checkpoint is not needed at runtime.

## Run recognition

After sourcing ROS, the built workspace, and the Python environment described in
the [package README](../README.md#follow-gesture-recognition), run from the
repository root:

```bash
ros2 launch urc_perception follow_gesture_recognition.launch.py \
  model_path:="$(pwd)/models/yolo26n-pose.onnx"
```

The model path must be absolute. A ROS camera image publisher and an action goal
are required before recognition processes frames.

For a newly trained or exported model, record its provenance and checksum and
repeat gesture validation before deployment. Different
exporter versions or settings may produce different files. Do not change the
expected checksum just to bypass failed verification.
