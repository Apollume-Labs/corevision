"""The parts of scripts/prepare_model.py that decide whether a model is good and complete."""

import importlib.util
import math
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "prepare_model.py"


@pytest.fixture
def script(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    for name in ("numpy", "onnx", "onnxruntime"):  # large, and not needed here
        monkeypatch.setitem(sys.modules, name, MagicMock())
    spec = importlib.util.spec_from_file_location("prepare_model", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "config").write_text("config")
    monkeypatch.setattr(sys, "argv", ["prepare_model.py", str(tmp_path), str(tmp_path / "config")])
    monkeypatch.setattr(module, "download", lambda target: target.write_text("original"))
    monkeypatch.setattr(module, "free_the_batch_size", lambda _s, target: target.write_text("new"))
    monkeypatch.setattr(module, "check", lambda *_: 0.0)
    return module


def test_a_good_model(script: ModuleType, tmp_path: Path) -> None:
    script.main()
    assert (tmp_path / "yolox_s" / "1" / "model.onnx").read_text() == "new"
    assert (tmp_path / "yolox_s" / "config.pbtxt").read_text() == "config"
    assert [f.name for f in (tmp_path / "yolox_s" / "1").iterdir()] == ["model.onnx"]
    script.main()  # nothing to do


@pytest.mark.parametrize("difference", [0.01, math.nan])
def test_other_results(
    script: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, difference: float
) -> None:
    monkeypatch.setattr(script, "check", lambda *_: difference)
    with pytest.raises(SystemExit):
        script.main()
    assert not (tmp_path / "yolox_s").exists()


def test_an_incomplete_folder_is_not_taken_as_done(script: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "yolox_s" / "1").mkdir(parents=True)
    (tmp_path / "yolox_s" / "1" / "model.onnx").write_text("new")
    with pytest.raises(SystemExit, match="not complete"):
        script.main()
