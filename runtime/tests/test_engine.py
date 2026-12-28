import os
from pathlib import Path

import pytest

from corevision_runtime.config import Config
from corevision_runtime.contract import Refused
from corevision_runtime.deepstream.engine import DeepStreamEngine
from corevision_runtime.labels import read_labels
from tests.conftest import PASSWORD, start_request

REPOSITORY = Path(__file__).parents[2]
TEMPLATES = REPOSITORY / "infra" / "deepstream" / "templates"


@pytest.fixture
def labels(tmp_path: Path) -> Path:
    folder = tmp_path / "labels"
    folder.mkdir()
    return folder


@pytest.fixture
def run_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "run"
    folder.mkdir()
    return folder


def model(**changes: object) -> dict[str, object]:
    return {"triton_model_name": "my-model", "triton_model_version": "3"} | changes


def test_the_default_model(labels: Path, run_folder: Path) -> None:
    engine = DeepStreamEngine("triton:8001", TEMPLATES, labels)
    command = engine.prepare(start_request(model=model()), run_folder)
    text = Path(command[-2]).read_text()
    assert command[-1] == "triton:8001"
    for expected in (
        'model_name: "my-model"',
        "version: 3",
        'url: "triton:8001"',
        "dims: [3, 640, 640]",
        "num_detected_classes: 80",
        'custom_parse_bbox_func: "NvDsInferParseYolox"',
        "confidence_threshold: 0.5000",
        'path: "/app/libcv_ds.so"',
        f'labelfile_path: "{(run_folder / "labels.txt").as_posix()}"',
    ):
        assert expected in text
    assert text.count("per_class_params") == 80
    assert text.count("{") == text.count("}")
    assert "$" not in text
    assert (run_folder / "labels.txt").read_bytes().count(b"\n") == 80


def test_no_password_in_files_or_command(labels: Path, run_folder: Path) -> None:
    engine = DeepStreamEngine("triton:8001", TEMPLATES, labels)
    command = engine.prepare(start_request(), run_folder)
    assert PASSWORD not in " ".join(command)
    assert all(PASSWORD not in file.read_text() for file in run_folder.iterdir())


def test_own_labels_decide_the_number_of_classes(labels: Path, run_folder: Path) -> None:
    (labels / "ppe.txt").write_bytes(b"\xef\xbb\xbfhelmet\r\nno helmet\r\n\r\n")
    engine = DeepStreamEngine("triton:8001", TEMPLATES, labels)
    start = start_request(model=model(labels_file="ppe.txt", input_shape="384x640"))
    text = Path(engine.prepare(start, run_folder)[-2]).read_text()
    assert "num_detected_classes: 2" in text
    assert "dims: [3, 384, 640]" in text
    assert (run_folder / "labels.txt").read_text() == "helmet\nno helmet\n"


@pytest.mark.parametrize("changes", [{"parser_type": "yolov8"}, {"input_shape": "600x640"}])
def test_unsupported_models(labels: Path, run_folder: Path, changes: dict[str, str]) -> None:
    engine = DeepStreamEngine("triton:8001", TEMPLATES, labels)
    with pytest.raises(Refused) as error:
        engine.prepare(start_request(model=model(**changes)), run_folder)
    assert error.value.code == "unsupported_model"


@pytest.mark.parametrize(
    "name",
    ["", ".", "..", "../secret.txt", "sub/a.txt", "..\\secret.txt", "/etc/passwd", "C:secret.txt",
     ".hidden", "missing.txt", "sub", "a.txt\n", "a.txt\0"],
)  # fmt: skip
def test_labels_outside_the_folder(labels: Path, name: str) -> None:
    (labels.parent / "secret.txt").write_text("secret\n")
    (labels / "a.txt").write_text("a\n")
    (labels / ".hidden").write_text("hidden\n")
    (labels / "sub").mkdir()
    (labels / "sub" / "a.txt").write_text("a\n")
    with pytest.raises(Refused) as error:
        read_labels(name, labels)
    assert error.value.code == "labels_not_found"


def test_labels_links(labels: Path) -> None:
    (labels.parent / "secret.txt").write_text("secret\n")
    (labels / "a.txt").write_text("a\n")
    try:
        os.symlink(labels.parent / "secret.txt", labels / "out.txt")
        os.symlink(labels / "a.txt", labels / "in.txt")
    except OSError:
        pytest.skip("this account may not create links")
    with pytest.raises(Refused):
        read_labels("out.txt", labels)
    assert read_labels("in.txt", labels) == ["a"]


def test_a_link_out_is_refused_by_where_it_leads(
    labels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same as above for accounts that may not create links."""
    (labels / "out.txt").write_text("a\n")
    real = Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        return labels.parent / "secret.txt" if self.name == "out.txt" else real(self, strict)

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(Refused) as error:
        read_labels("out.txt", labels)
    assert error.value.code == "labels_not_found"


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"a\n\nb\n",
        b"a\n" * 1001,
        b"x" * 128,
        "\u00e9".encode() * 64,
        b"\xff\xfe",
        b"a\x00b\n",
        b"a" * 70_000,
    ],
)
def test_bad_labels(labels: Path, content: bytes) -> None:
    (labels / "bad.txt").write_bytes(content)
    with pytest.raises(Refused) as error:
        read_labels("bad.txt", labels)
    assert error.value.code == "bad_labels"


def test_the_longest_label(labels: Path) -> None:
    name = "\u00e9" * 63 + "x"  # 127 bytes: DeepStream has room for that and a zero
    (labels / "long.txt").write_text(name + "\n", encoding="utf-8")
    assert read_labels("long.txt", labels) == [name]


def test_config_from_the_environment() -> None:
    config = Config.from_env({"TRITON_HOST": "gpu-1", "TRITON_GRPC_PORT": "9001"})
    assert (config.triton_url, config.report_url) == ("gpu-1:9001", "")


@pytest.mark.parametrize(
    "env",
    [
        {"TRITON_HOST": 'x" }'},
        {"TRITON_GRPC_PORT": "abc"},
        {"CV_REPORT_URL": "file:///etc/passwd"},
        {"LOG_LEVEL": "LOUD"},
    ],
)
def test_bad_configuration_is_refused(env: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        Config.from_env(env)
