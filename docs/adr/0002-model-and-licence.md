# 0002. YOLOX-S as the default detector

Status: accepted, 2026-12-26

## Context

Nightglass is MIT. The default model must not add obligations that MIT users do not expect, which
excludes AGPL-3.0 detectors. Triton must serve it, with one batch holding several cameras.

## Decision

- Default model: **YOLOX-S**, 640x640, 80 COCO classes, by Megvii.
- Source: `yolox_s.onnx` from the YOLOX release `0.1.1rc0`,
  `https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx`,
  SHA-256 `c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063`.
- A script downloads it, checks the hash and makes the batch size dynamic: the first value of three
  `Reshape` shapes changes from 1 to 0. The model is not stored in the repository.
- Triton serves the ONNX file by default. A TensorRT engine is an optional step, because it only works
  on the GPU model and TensorRT version it was built with.
- `parser_type: "yolox"` means:

| Setting | Value |
|---|---|
| Input | `images`, float32, `[batch, 3, 640, 640]`, BGR, values 0 to 255, no normalisation |
| Resize | keep the aspect ratio, padding at the right and bottom |
| Output | `output`, float32, `[batch, 8400, 85]`: x, y, w, h, objectness, 80 class scores |
| Decoding | strides 8, 16, 32; `x = (x + column) * stride`, `w = exp(w) * stride`; score = objectness * class |
| Parser function | `NvDsInferParseYolox` in `/app/libng_ds.so` |

  Models from the YOLOv5/v8 families have another output layout and need another parser.

## Evidence

- The changed file gives the same output as the original: batch 4 against 4 times batch 1 on random
  input, largest difference 0.0 (ONNX Runtime, CPU).
- On the test clip, buses, people and bicycles are found and tracked.
- Triton 25.12 served it on an RTX 3060 under WSL2 in three ways: ONNX Runtime with CUDA, ONNX Runtime
  with TensorRT, and a TensorRT engine with FP16. The two TensorRT ways were faster. No figures are
  given here. Accuracy was not measured.

## Licences

- YOLOX code: Apache-2.0, compatible with MIT. Its licence text and the copyright of Megvii Inc. must
  go with any copy, and the change above must be stated.
- YOLOX weights: published in the same repository, with no separate licence. They are treated as
  Apache-2.0. They were trained on COCO, whose images have their own terms.
- Triton: BSD-3-Clause; its container image also holds NVIDIA software under NVIDIA's terms.
- Test clip: "Traffic on Slovenska street" by Sounds of Changes, CC BY 3.0,
  `https://commons.wikimedia.org/wiki/File:Traffic_on_Slovenska_street.webm`. Credit the author and
  say that it was resized and the sound removed.

## Consequences

- The dynamic batch size is what allows several cameras in one request.
- Changing the model's input to uint8 and shrinking its output inside the graph would cut the data
  sent to Triton. This was not tried.
