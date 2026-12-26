# Use a model

A model has three parts: its file in Triton's folder, its class names, and its entry in Nightglass.

## The default model

YOLOX-S, a detector for 80 everyday classes. Download and prepare it once:

```
docker compose -f compose.assets.yml run --rm model
```

The script checks the SHA-256 of the download and compares the results of the changed file with the
original. It writes `infra/triton/model_repo/yolox_s`, which stays out of git. Restart Triton
(`docker compose --profile gpu restart triton`) and register the model:

```
curl --json '{"name": "YOLOX-S", "triton_model_name": "yolox_s", "parser_type": "yolox"}' \
  http://127.0.0.1:8000/api/v1/models
```

A pipeline's `batch_size` must not be above `max_batch_size` in the model's `config.pbtxt`, which is 8.

### Optional: a TensorRT engine

```
docker compose -f compose.assets.yml run --rm engine
```

This builds a second model, `yolox_s_trt`, and takes minutes. The engine only works with the GPU model
and the Triton version it was built with, so build it again after changing either. See
[ADR 0002](adr/0002-model-and-licence.md) for the choice between both.

## Which models work

Nightglass is not tied to one kind of object: a pipeline finds whatever classes its model was trained
for. What matters is the shape of the model's input and output.

| | Works today, `parser_type: "yolox"` |
|---|---|
| Task | Detector that gives bounding boxes |
| File | ONNX, or a TensorRT engine built from it for your GPU |
| Input | `images`, float32, `[batch, 3, height, width]`, BGR, values 0 to 255 |
| Output | `output`, float32, `[batch, boxes, 5 + classes]`, undecoded YOLOX values |

Nothing else works yet: not YOLOv5, YOLOv8 or later YOLO families, not SSD, RT-DETR or DETR, and no
classification, segmentation or pose models. A new output format needs three things:

1. a parser function in `runtime/native/ng_ds.cpp` that turns the model's output into boxes,
2. an entry for its `parser_type`, input order and value range in
   `runtime/nightglass_runtime/deepstream/engine.py`,
3. a test with a known picture and its expected boxes.

Check the licence of a model before you use it. Some, such as AGPL-3.0 ones, put duties on your product.

## Your own model

1. Export it to ONNX with the input `images` and the output `output`, as described in
   [ADR 0002](adr/0002-model-and-licence.md). Height and width must be multiples of 32. For more than
   one camera in a request, the batch size must be free; `scripts/prepare_model.py` shows how.
2. Put it in `infra/triton/model_repo/<name>/1/model.onnx`, with a `config.pbtxt` beside the folder
   `1`. Copy [yolox_s.config.pbtxt](../infra/triton/yolox_s.config.pbtxt) and change the name and the
   sizes. Restart Triton.
3. Put the class names in `infra/labels/<file>.txt`: UTF-8, one name per line, in the order of the
   model's classes, at most 1000. The number of lines is the number of classes.
4. Register it with `"labels_file": "<file>.txt"`, and `"input_shape": "<height>x<width>"` if it is not
   640x640. `labels_file` is a plain file name: folders and links that lead out are refused.

Label files are read at each start of a pipeline, so a change needs a restart of the pipeline only.

## When it does not work

| `last_error` or answer | Meaning |
|---|---|
| Triton could not run the model | The model is missing in Triton, failed to load, or has other inputs or outputs. See `docker compose logs triton`. |
| Unknown parser type | Only `yolox` is supported. |
| The labels file is not a file in the labels folder | It is not directly in `infra/labels`, or not a plain name. |
| Names are wrong or shifted | The lines are not in the order of the model's classes. |
