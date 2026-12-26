"""Download the default detector, YOLOX-S, and put it into Triton's model folder.

Run it with: docker compose -f compose.assets.yml run --rm model

YOLOX is by Megvii Inc., Apache-2.0. Two things are changed in the file: the batch size becomes
free, so that several cameras fit into one request, and the stored shapes in between are removed.
"""

import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
from onnx import numpy_helper

URL = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx"
SHA256 = "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"
SIZE = 35_858_002


def download(target: Path) -> None:
    with urllib.request.urlopen(URL, timeout=60) as answer:
        data = answer.read(SIZE + 1)
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        sys.exit(f"The download has another content than expected (SHA-256 {digest}). Stopped.")
    target.write_bytes(data)


def free_the_batch_size(source: Path, target: Path) -> None:
    model = onnx.load(source)
    graph = model.graph
    values = {i.name: numpy_helper.to_array(i) for i in graph.initializer}
    values |= {
        node.output[0]: numpy_helper.to_array(node.attribute[0].t)
        for node in graph.node
        if node.op_type == "Constant"
    }
    for node in graph.node:
        if node.op_type == "Reshape" and values[node.input[1]][0] == 1:
            shape = values[node.input[1]].copy()
            shape[0] = 0  # "as in the input"
            graph.initializer.append(numpy_helper.from_array(shape, node.input[1] + "_free"))
            node.input[1] += "_free"
    # The old shapes are no longer used by any node.
    used = {name for node in graph.node for name in node.input}
    kept = [i for i in graph.initializer if i.name in used]
    del graph.initializer[:]
    graph.initializer.extend(kept)
    for value in (*graph.input, *graph.output):
        value.type.tensor_type.shape.dim[0].dim_param = "batch"
    del graph.value_info[:]
    onnx.checker.check_model(model)
    onnx.save(model, target)


def check(original: Path, changed: Path) -> float:
    """The largest difference between a batch of four and four single pictures."""
    one, four = (
        ort.InferenceSession(path, providers=["CPUExecutionProvider"])
        for path in (original, changed)
    )
    pictures = np.random.default_rng(0).uniform(0, 255, (4, 3, 640, 640)).astype("f4")
    expected = np.concatenate([one.run(None, {"images": pictures[i : i + 1]})[0] for i in range(4)])
    return float(np.abs(expected - four.run(None, {"images": pictures})[0]).max())


def main() -> None:
    repository, config = Path(sys.argv[1]), Path(sys.argv[2])
    folder = repository / "yolox_s"
    if folder.exists():
        if (folder / "1" / "model.onnx").exists() and (folder / "config.pbtxt").exists():
            print(f"{folder} is already there. Delete it to make it again.")
            return
        sys.exit(f"{folder} is not complete. Delete it and run this again.")
    # Triton looks at folders whose name is a model's: work next to it until all is checked.
    work = repository / ".yolox_s.partial"
    shutil.rmtree(work, ignore_errors=True)
    (work / "1").mkdir(parents=True)
    original, changed = work / "original.onnx", work / "1" / "model.onnx"
    print(f"Downloading {URL}")
    download(original)
    free_the_batch_size(original, changed)
    if not (difference := check(original, changed)) <= 1e-3:  # also when it is not a number
        sys.exit(f"The changed model gives other results (difference {difference}). Stopped.")
    print(f"Batch of 4 against 4 single pictures: largest difference {difference}")
    original.unlink()
    shutil.copyfile(config, work / "config.pbtxt")
    work.rename(folder)  # in one step, so the folder is there completely or not at all
    print("Ready: model yolox_s, version 1, parser_type yolox. Restart Triton to load it.")


if __name__ == "__main__":
    main()
