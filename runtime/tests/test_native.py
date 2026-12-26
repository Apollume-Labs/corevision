"""The C++ headers in native/, compiled without DeepStream. Needs g++ or the package ziglang."""

import ctypes
import importlib.util
import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

WIDTH, HEIGHT = 64, 64
ROWS = 8 * 8 + 4 * 4 + 2 * 2


@pytest.fixture(scope="module")
def library(tmp_path_factory: pytest.TempPathFactory) -> ctypes.CDLL:
    if shutil.which("g++"):
        compiler = ["g++", "-fPIC"]
    elif importlib.util.find_spec("ziglang"):
        compiler = [sys.executable, "-m", "ziglang", "c++"]
    else:
        pytest.skip("needs a C++ compiler")
    target = tmp_path_factory.mktemp("native") / (
        "test.dll" if sys.platform == "win32" else "test.so"
    )
    source = Path(__file__).with_name("native_api.cpp")
    flags = ["-std=c++17", "-O1", "-Wall", "-shared"]
    export = ["-Wl,--export-all-symbols"] if sys.platform == "win32" else []
    subprocess.run([*compiler, *flags, *export, str(source), "-o", str(target)], check=True)
    return ctypes.CDLL(str(target))


def decode(
    library: ctypes.CDLL, rows: dict[int, list[float]], thresholds: list[float], row: int = 7
) -> list[list[float]]:
    values = [0.0] * (ROWS * row)
    for i, content in rows.items():
        values[i * row : i * row + len(content)] = content
    out = (ctypes.c_float * 600)()
    count = library.test_decode(
        (ctypes.c_float * len(values))(*values),
        ROWS,
        row,
        WIDTH,
        HEIGHT,
        (ctypes.c_float * max(1, len(thresholds)))(*thresholds),
        len(thresholds),
        out,
        100,
    )
    return [list(out[i * 6 : i * 6 + 6]) for i in range(count)]


def test_a_box(library: ctypes.CDLL) -> None:
    # Row 9 is column 1, line 1 of the grid with stride 8.
    size = math.log(2)
    [box] = decode(library, {9: [0.5, 1.5, size, size, 0.9, 0.1, 0.8]}, [0.5, 0.5])
    assert box == pytest.approx([1, 0.72, 4, 12, 16, 16], abs=1e-3)


def test_low_thresholds_have_an_effect(library: ctypes.CDLL) -> None:
    rows = {9: [0.5, 0.5, 0.0, 0.0, 0.04, 0.9, 0.0]}
    assert len(decode(library, rows, [0.01, 0.01])) == 1
    assert decode(library, rows, [0.05, 0.05]) == []


def test_values_that_are_not_finite_are_skipped(library: ctypes.CDLL) -> None:
    nan, inf = math.nan, math.inf
    rows = {
        1: [nan, 0.5, 0.0, 0.0, 0.9, 0.9, 0.0],
        2: [0.5, 0.5, 500.0, 0.0, 0.9, 0.9, 0.0],
        3: [0.5, 0.5, 0.0, 0.0, nan, 0.9, 0.0],
        4: [0.5, 0.5, 0.0, 0.0, 0.9, nan, nan],
        5: [0.5, inf, 0.0, 0.0, 0.9, 0.9, 0.0],
        6: [0.5, 0.5, 0.0, 0.0, 0.9, 0.9, 0.0],
    }
    assert len(decode(library, rows, [0.5, 0.5])) == 1


def test_a_row_that_is_too_short_or_no_classes(library: ctypes.CDLL) -> None:
    assert decode(library, {}, [0.5], row=5) == []
    assert decode(library, {1: [0.5, 0.5, 0.0, 0.0, 1.0, 1.0, 1.0]}, []) == []


def test_which_boxes_are_drawn(library: ctypes.CDLL) -> None:
    def drawn(score: float, min_score: float) -> bool:
        return bool(library.test_drawn(ctypes.c_float(score), ctypes.c_float(min_score)))

    assert drawn(0.7, 0.7)
    assert drawn(0.6996, 0.7)  # 0.700 in the event
    assert not drawn(0.6994, 0.7)
    assert not drawn(0.5, 0.7)


def label(
    library: ctypes.CDLL, name: str, left: float, top: float, shrink: float = 1, score: float = 0.94
) -> tuple[str, int, int]:
    text, at = ctypes.create_string_buffer(300), (ctypes.c_uint * 2)()
    numbers = [ctypes.c_float(v) for v in (score, left, top, 14, shrink, 1280, 720)]
    library.test_label(name.encode(), *numbers, text, at)
    return text.value.decode(), at[0], at[1]


def test_labels(library: ctypes.CDLL) -> None:
    text, x, y = label(library, "bus", 100, 200)
    assert text == "Bus 94%"
    assert x == 100
    assert 160 < y < 190  # above the box
    assert label(library, "no helmet", 0, 0, score=0.999)[0] == "No helmet 100%"
    assert label(library, "\u00e9l\u00e9phant", 0, 0)[0] == "\u00e9l\u00e9phant 94%"


def test_labels_stay_inside_the_picture(library: ctypes.CDLL) -> None:
    _, x, y = label(library, "traffic light", 1270, 3)
    assert x + len("Traffic light 94%") * 14 * 0.7 < 1280
    assert y == 3  # no room above, so inside the box
    # In a grid of 2 by 2 the picture is halved later, but the letters are not.
    _, x, _ = label(library, "traffic light", 1270, 3, shrink=2)
    assert x + len("Traffic light 94%") * 14 * 0.7 * 2 < 1280
    _, _, y = label(library, "bus", 0, 40, shrink=2)
    assert y == 40
