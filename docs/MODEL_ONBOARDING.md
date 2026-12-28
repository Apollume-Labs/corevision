# Use a model

A model has three parts: its file in Triton's folder, its class names, and its entry in Nightglass.

## The default model

YOLOX-S, a detector for 80 everyday classes. Download and prepare it once:

```
docker compose -f compose.assets.yml run --rm model
```

The script checks the SHA-256 of the download and compares the results of the changed file with the
original. It writes `infra/triton/model_repo/yolox_s`, which stays out of git. Restart Triton
(`docker compose --profile gpu restart triton`). Then open **Models** in the dashboard, choose **Add a
detection model**, and take `yolox_s` with the name YOLOX-S.

A program can do the same with an [API token](DEPLOYMENT.md#the-login) that has `control`, here in `$TOKEN`:

```
curl --header "Authorization: Bearer $TOKEN" \
  --json '{"name": "YOLOX-S", "triton_model_name": "yolox_s", "parser_type": "yolox"}' \
  http://127.0.0.1:8000/api/v1/models
```

In Windows PowerShell use Git Bash for this command.

`max_batch_size` in the model's `config.pbtxt` is the most pictures in one request, here 8. The runtime asks
Triton for it at each start:

- A pipeline without a `batch_size` puts one picture of each camera into a request, or as many as the
  model takes. The pictures of more cameras go into several requests, so there can be more cameras than
  `max_batch_size`.
- If Triton is still starting, the runtime asks again for some seconds. Without an answer a pipeline for
  several cameras goes on with one picture in each request, and the log of the runtime has a warning. The
  log always names the batch size that is used.
- A `batch_size` above it is refused: the pipeline ends in `ERROR` and `last_error` has both numbers.

### Optional: a TensorRT engine

```
docker compose -f compose.assets.yml run --rm engine
```

This builds a second model, `yolox_s_trt`, and takes minutes. The engine only works with the GPU model
and the Triton version it was built with, so build it again after changing either.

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
| The batch size is too large | It is above `max_batch_size` of the model. Lower it, or set it to `null`. |
| Unknown parser type | Only `yolox` is supported. |
| The labels file is not a file in the labels folder | It is not directly in `infra/labels`, or not a plain name. |
| Names are wrong or shifted | The lines are not in the order of the model's classes. |
