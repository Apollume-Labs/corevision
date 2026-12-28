"""Turns a start request into the files and the command of a DeepStream worker."""

import sys
from dataclasses import dataclass
from pathlib import Path
from string import Template

from corevision_runtime.contract import Refused, Start
from corevision_runtime.labels import read_labels


@dataclass(frozen=True)
class Family:
    """How the models of one `parser_type` take a picture and give boxes back."""

    input_name: str
    output_name: str
    color_format: str
    scale_factor: str
    parser_function: str
    default_shape: str
    shape_multiple: int


FAMILIES = {
    "yolox": Family(
        input_name="images",
        output_name="output",
        color_format="IMAGE_FORMAT_BGR",
        scale_factor="1.0",
        parser_function="NvDsInferParseYolox",
        default_shape="640x640",
        shape_multiple=32,
    )
}


@dataclass(frozen=True)
class DeepStreamEngine:
    triton_url: str
    templates: Path
    labels: Path
    name: str = "deepstream"

    def classes(self, labels_file: str | None) -> list[str]:
        return read_labels(labels_file, self.labels)

    def prepare(self, start: Start, folder: Path) -> list[str]:
        labels = self.classes(start.model.labels_file)
        labels_path = folder / "labels.txt"
        labels_path.write_text("\n".join(labels) + "\n", encoding="utf-8", newline="\n")
        config = folder / "nvinferserver.pbtxt"
        text = self.render(start, len(labels), labels_path)
        config.write_text(text, encoding="utf-8", newline="\n")
        return [
            sys.executable,
            "-m",
            "corevision_runtime.deepstream.worker",
            str(config),
            self.triton_url,
        ]

    def render(self, start: Start, classes: int, labels_path: Path) -> str:
        model, settings = start.model, start.settings
        family = FAMILIES.get(model.parser_type or "yolox")
        if family is None:
            known = ", ".join(FAMILIES)
            raise Refused(422, "unsupported_model", f"Unknown parser type. Supported: {known}.")
        height, width = map(int, (model.input_shape or family.default_shape).split("x"))
        if height % family.shape_multiple or width % family.shape_multiple:
            raise Refused(
                422,
                "unsupported_model",
                f"The input shape must consist of multiples of {family.shape_multiple}.",
            )
        threshold = f"{settings.threshold:.4f}"
        template = Template((self.templates / "nvinferserver.pbtxt.tmpl").read_text("utf-8"))
        return template.substitute(
            input_name=family.input_name,
            input_height=height,
            input_width=width,
            output_name=family.output_name,
            triton_model_name=model.triton_model_name,
            triton_model_version=model.triton_model_version,
            triton_grpc_url=self.triton_url,
            color_format=family.color_format,
            scale_factor=family.scale_factor,
            labels_path=labels_path.as_posix(),
            num_classes=classes,
            # Without an entry of its own, a class gets no threshold from DeepStream.
            per_class_params="\n".join(
                f"      per_class_params {{ key: {i} value {{ pre_threshold: {threshold} }} }}"
                for i in range(classes)
            ),
            threshold=threshold,
            parser_function=family.parser_function,
            infer_interval=settings.infer_interval,
        )
