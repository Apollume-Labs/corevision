#!/bin/sh
# Optional: build a TensorRT engine of YOLOX-S as a second model, yolox_s_trt.
# Run it with: docker compose -f compose.assets.yml run --rm engine
#
# It takes minutes, and the engine only works with this GPU model and this Triton version.
set -eu
models=$1

if [ ! -e "$models/yolox_s/1/model.onnx" ]; then
  echo "Prepare the model first: docker compose -f compose.assets.yml run --rm model" >&2
  exit 1
fi
work="$models/.yolox_s_trt.partial"
rm -rf "$work"
mkdir -p "$work/1"
/usr/src/tensorrt/bin/trtexec --onnx="$models/yolox_s/1/model.onnx" \
  --saveEngine="$work/1/model.plan" --fp16 --skipInference \
  --minShapes=images:1x3x640x640 --optShapes=images:4x3x640x640 --maxShapes=images:8x3x640x640
sed -e 's/"yolox_s"/"yolox_s_trt"/' -e 's/"onnxruntime"/"tensorrt"/' \
  "$models/yolox_s/config.pbtxt" > "$work/config.pbtxt"
rm -rf "$models/yolox_s_trt"
mv "$work" "$models/yolox_s_trt"
echo "Ready: model yolox_s_trt, version 1, parser_type yolox. Restart Triton to load it."
