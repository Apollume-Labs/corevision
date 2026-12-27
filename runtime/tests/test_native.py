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
    library: ctypes.CDLL,
    name: str,
    left: float,
    top: float,
    shrink: float = 1,
    score: float = 0.94,
    height: int = 720,
    font_size: float | None = None,
) -> tuple[str, int, int]:
    text, at = ctypes.create_string_buffer(300), (ctypes.c_uint * 2)()
    numbers = [
        ctypes.c_float(v) for v in (score, left, top, font_size or round(height / 50), shrink)
    ]
    numbers += [ctypes.c_float(height * 16 / 9), ctypes.c_float(height)]
    library.test_label(name.encode(), *numbers, text, at)
    return text.value.decode(), at[0], at[1]


def test_labels(library: ctypes.CDLL) -> None:
    text, x, y = label(library, "bus", 100, 200)
    assert text == "Bus 94%"
    assert x == 100
    assert 160 < y < 190  # above the box
    assert label(library, "no helmet", 0, 0, score=0.999)[0] == "No helmet 100%"
    assert label(library, "\u00e9l\u00e9phant", 0, 0)[0] == "\u00e9l\u00e9phant 94%"


# Labels with their background as nvdsosd drew them, measured in pictures of the preview.
DRAWN = [
    (720, "bus", 0.84, 96, 28),
    (720, "person", 0.79, 122, 28),
    (720, "bicycle", 0.72, 124, 28),
    (1080, "bus", 0.96, 150, 44),
    (1080, "person", 0.88, 196, 42),
    (1080, "bicycle", 0.79, 199, 44),
    (1080, "handbag", 0.57, 230, 44),
]


@pytest.mark.parametrize("side", [1, 2, 3])
@pytest.mark.parametrize(("height", "name", "score", "drawn_width", "drawn_height"), DRAWN)
def test_labels_stay_inside_their_tile(
    library: ctypes.CDLL,
    side: int,
    height: int,
    name: str,
    score: float,
    drawn_width: int,
    drawn_height: int,
) -> None:
    """The picture of a camera is made smaller for its tile, but the letters are not."""
    width = height * 16 / 9
    text, x, y = label(library, name, width - 5, height - 2, side, score, height)
    assert text == f"{name.capitalize()} {score:.0%}"  # not cut
    assert x / side + drawn_width <= width / side
    assert x / side + drawn_width > width / side - 40  # and not far away from its box
    assert y / side + drawn_height <= height / side
    _, x, y = label(library, name, 7, 3, side, score, height)
    assert (x, y) == (7, 3)  # no room above, so inside the box


@pytest.mark.parametrize(
    ("height", "sizes"),
    [
        (720, {1: 14, 2: 11, 3: 10, 4: 9, 5: 8, 8: 8}),
        (1080, {1: 22, 2: 17, 3: 15, 8: 11}),
        (270, {1: 8, 3: 8}),  # smaller letters cannot be read
    ],
)
def test_letters_are_smaller_in_a_grid(
    library: ctypes.CDLL, height: int, sizes: dict[int, int]
) -> None:
    """The dashboard can show one tile alone, and larger. The tile's width follows its height."""
    library.test_font_size.restype = ctypes.c_float
    found = {n: library.test_font_size(ctypes.c_float(height), n) for n in sizes}
    assert found == sizes


@pytest.mark.parametrize("columns", [2, 3, 4])
def test_labels_at_the_size_for_a_grid(library: ctypes.CDLL, columns: int) -> None:
    library.test_font_size.restype = ctypes.c_float
    size = library.test_font_size(ctypes.c_float(720), columns)
    text, x, y = label(library, "handbag", 1275, 718, columns, 0.86, font_size=size)
    assert text == "Handbag 86%"
    # As wide and as high as 14 points, measured, in proportion.
    assert x / columns + 144 * size / 14 <= 1280 / columns
    assert y / columns + 28 * size / 14 <= 720 / columns


def test_a_label_that_is_wider_than_its_tile_is_cut(library: ctypes.CDLL) -> None:
    # 64 cameras: a tile is 160 pixels wide.
    text, _, _ = label(library, "fire hydrant", 1270, 300, shrink=8)
    assert text.startswith("Fire")
    assert text.endswith("\u2026 94%")
    # Whole characters go, also those of several bytes.
    text, _, _ = label(library, "\u00e9" * 60, 1270, 300, shrink=3)
    assert text.strip("\u00e9") == "\u2026 94%"
    # At least the score is left, and nothing at all when even that has no room.
    assert label(library, "bus", 0, 300, shrink=16)[0] == "94%"
    assert label(library, "bus", 0, 300, shrink=40)[0] == ""
