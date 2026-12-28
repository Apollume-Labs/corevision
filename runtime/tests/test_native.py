"""The C++ headers in native/, compiled without DeepStream. Needs g++ or the package ziglang."""

import ctypes
import importlib.util
import math
import random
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


def corners(library: ctypes.CDLL, *box: float, line: int = 2) -> set[tuple[int, ...]]:
    out = (ctypes.c_uint * 32)()
    numbers = [ctypes.c_float(v) for v in box]
    size = (ctypes.c_float(1280), ctypes.c_float(720))
    library.test_corners(*numbers, ctypes.c_uint(line), *size, out)
    return {tuple(out[i : i + 4]) for i in range(0, 32, 4)}


def test_corners_leave_the_middle_of_each_side_free(library: ctypes.CDLL) -> None:
    # From 100, 200 to 200, 300: a line is 24 long, and half its width longer at the corner.
    assert corners(library, 100, 200, 100, 100) == {
        (99, 200, 124, 200),
        (100, 200, 100, 224),
        (176, 200, 201, 200),
        (200, 200, 200, 224),
        (99, 300, 124, 300),
        (100, 276, 100, 300),
        (176, 300, 201, 300),
        (200, 276, 200, 300),
    }


def test_corners_stay_inside_the_picture(library: ctypes.CDLL) -> None:
    for line in corners(library, -20, -10, 1400, 800, line=6):
        assert all(0 <= x <= 1279 for x in line[::2])
        assert all(0 <= y <= 719 for y in line[1::2])


def test_lines_are_as_thin_in_a_grid(library: ctypes.CDLL) -> None:
    def width(height: float, columns: int, followed: bool = False) -> int:
        return int(library.test_line_width(ctypes.c_float(height), columns, followed))

    assert (width(720, 1), width(720, 2), width(1080, 1), width(360, 1)) == (3, 5, 4, 3)
    assert (width(720, 1, True), width(720, 2, True)) == (4, 7)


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
        (720, {1: 14, 2: 11, 3: 10, 8: 10}),
        (1080, {1: 22, 2: 17, 3: 15, 8: 11}),
        (270, {1: 10, 3: 10}),  # nvdsosd draws no smaller letters
    ],
)
def test_letters_are_smaller_in_a_grid(
    library: ctypes.CDLL, height: int, sizes: dict[int, int]
) -> None:
    """The dashboard can show one tile alone, and larger. The tile's width follows its height."""
    library.test_font_size.restype = ctypes.c_float
    found = {n: library.test_font_size(ctypes.c_float(height), n) for n in sizes}
    assert found == sizes


NAMES = ("Person 94%", "Bicycle 87%", "Handbag 51%", "Traffic light 87%")
# What nvdsosd draws at these letter sizes, measured from the place of a label: how far
# down it goes, and how far to the right with each of the names. 8 and 9 points give the same as 10.
MEASURED = [
    (10, 21, (86, 89, 100, 118)),
    (11, 22, (96, 99, 112, 130)),
    (14, 29, (124, 127, 146, 168)),
    (15, 30, (132, 137, 156, 180)),
    (17, 36, (150, 151, 174, 200)),
    (22, 45, (196, 199, 230, 264)),
]


@pytest.mark.parametrize(("size", "down", "right"), MEASURED)
def test_a_label_has_the_room_that_is_drawn(
    library: ctypes.CDLL, size: int, down: int, right: tuple[int, ...]
) -> None:
    for text, drawn in zip(NAMES, right, strict=True):
        name, _, percent = text.rpartition(" ")
        # In the lower right corner the place of a label shows how much room it was given.
        found, x, y = label(library, name, 1279, 719, score=int(percent[:-1]) / 100, font_size=size)
        assert found == text
        assert 0 <= 1280 - x - drawn <= 4, text
        assert 0 <= 720 - y - down <= 4, text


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


Label = tuple[float, float, float, float]  # x, y, width, height in the tile


def lay_out(
    library: ctypes.CDLL,
    boxes: list[tuple[float, float, float, float, float]],
    side: int = 1,
    height: int = 720,
    name: str = "person",
    places: list[int] | None = None,
) -> list[Label | None]:
    """`boxes` are score, left, top, width and height, in pixels of the tile. `places` are where the
    labels of the picture before were, and change to the new ones."""
    kept = (ctypes.c_int * len(boxes))(*(places or []))
    library.test_font_size.restype = ctypes.c_float
    size = library.test_font_size(ctypes.c_float(height), side)
    values = [v if i == 0 else v * side for box in boxes for i, v in enumerate(box)]
    out = (ctypes.c_float * (4 * len(boxes)))()
    library.test_layout(
        (ctypes.c_char_p * len(boxes))(*[name.encode()] * len(boxes)),
        (ctypes.c_float * len(values))(*values),
        len(boxes),
        kept,
        *(ctypes.c_float(v) for v in (size, side, height * 16 / 9, height)),
        out,
    )
    if places is not None:
        places[:] = kept
    labels = [(out[i], out[i + 1], out[i + 2], out[i + 3]) for i in range(0, len(out), 4)]
    return [label if label[2] else None for label in labels]


def overlap(a: Label, b: Label) -> bool:
    def common(i: int) -> float:
        return min(a[i] + a[i + 2], b[i] + b[i + 2]) - max(a[i], b[i])

    return common(0) > 0.01 and common(1) > 0.01


@pytest.mark.parametrize(("height", "side"), [(720, 1), (720, 2), (1080, 3), (270, 3), (720, 8)])
def test_no_label_covers_another_one(library: ctypes.CDLL, height: int, side: int) -> None:
    tile_width, tile_height = height * 16 / 9 / side, height / side
    chance = random.Random(1)
    for count in (1, 2, 5, 20, 100) * 10:
        boxes = []
        for _ in range(count):
            left, top = chance.uniform(0, tile_width - 2), chance.uniform(0, tile_height - 2)
            width, tall = chance.uniform(1, tile_width - left), chance.uniform(1, tile_height - top)
            if chance.random() < 0.7:  # most objects are small
                width, tall = min(width, tile_width / 12), min(tall, tile_height / 8)
            boxes.append((chance.uniform(0.2, 1), left, top, width, tall))
        places = [chance.randrange(4) for _ in boxes]  # wherever they were before
        labels = lay_out(library, boxes, side, height, places=places)
        assert labels[max(range(count), key=lambda i: boxes[i][0])]
        shown = [label for label in labels if label]
        for i, (x, y, width, tall) in enumerate(shown):
            assert x >= 0
            assert y >= 0
            assert x + width <= tile_width + 0.01
            assert y + tall <= tile_height + 0.01
            assert not any(overlap(shown[i], other) for other in shown[:i])


def test_the_places_of_a_label(library: ctypes.CDLL) -> None:
    def place(*boxes: tuple[float, float, float, float, float]) -> Label | None:
        return lay_out(library, [*boxes])[-1]

    first = (0.9, 100.0, 300.0, 200.0, 200.0)
    above = place(first)
    assert above
    assert above[0] == 100
    assert above[1] + above[3] <= 300
    inside = place(first, (0.8, 110.0, 300.0, 200.0, 200.0))
    assert inside
    assert inside[:2] == (110, 300)
    below = place(first, (0.8, 110.0, 300.0, 200.0, 200.0), (0.7, 120.0, 300.0, 200.0, 200.0))
    assert below
    assert below[:2] == (120, 500)
    four = [(0.9 - i / 10, 100.0 + 10 * i, 300.0, 200.0, 200.0) for i in range(4)]
    assert place(*four) is None
    # A label would hide a small object, so it goes below.
    small = place((0.9, 100.0, 300.0, 20.0, 30.0), (0.8, 110.0, 300.0, 20.0, 30.0))
    assert small
    assert small[:2] == (110, 330)
    # No room above: into the box, however small it is.
    assert place((0.9, 100.0, 5.0, 20.0, 30.0)) == (100, 5, above[2], above[3])


def test_the_order_of_the_boxes_does_not_matter(library: ctypes.CDLL) -> None:
    boxes = [(0.9 - i / 10, 100.0 + 10 * i, 300.0, 200.0, 200.0) for i in range(4)]
    assert lay_out(library, boxes[::-1]) == lay_out(library, boxes)[::-1]


def test_labels_do_not_jump_when_scores_change_a_little(library: ctypes.CDLL) -> None:
    def scene(*scores: float) -> list[tuple[float, float, float, float, float]]:
        return [(s, 100.0 + 10 * i, 300.0, 20.0, 30.0) for i, s in enumerate(scores)]

    above, below, none = 1, 3, 0
    places = [0, 0, 0]
    lay_out(library, scene(0.80, 0.79, 0.78), places=places)
    assert places == [above, below, none]
    for scores in ((0.79, 0.80, 0.78), (0.78, 0.79, 0.80), (0.80, 0.70, 0.79)):
        kept = list(places)
        lay_out(library, scene(*scores), places=kept)
        if max(scores) == scores[2]:
            assert kept[2] != none  # the highest score always has its label
        else:
            assert kept == places
    # One that is clearly higher gets the place.
    lay_out(library, scene(0.80, 0.60, 0.75), places=places)
    assert places == [above, none, below]


UNTRACKED = 2**64 - 1
TRACKED_ONLY = -0.1  # what DeepStream writes when only the tracker has found the object


def scores(
    library: ctypes.CDLL, *objects: tuple[int, int, int, float]
) -> tuple[list[float | None], int]:
    """`objects` are camera, number of the picture, track and the confidence of the model.

    Gives the score of each, and how many tracks are remembered at the end."""
    cameras, pictures, tracks, confidences = zip(*objects, strict=True)
    count, out = len(objects), (ctypes.c_float * len(objects))()
    kept = library.test_scores(
        (ctypes.c_uint * count)(*cameras),
        (ctypes.c_int * count)(*pictures),
        (ctypes.c_uint64 * count)(*tracks),
        (ctypes.c_float * count)(*confidences),
        count,
        out,
    )
    return [None if score < 0 else round(score, 3) for score in out], kept


def test_a_score_stays_until_the_model_gives_another(library: ctypes.CDLL) -> None:
    found, kept = scores(
        library,
        (0, 1, 7, 0.74),
        (0, 2, 7, TRACKED_ONLY),
        (0, 3, 7, TRACKED_ONLY),
        (0, 4, 7, 0.71),
        (0, 5, 7, TRACKED_ONLY),
    )
    assert found == [0.74, 0.74, 0.74, 0.71, 0.71]
    assert kept == 1


def test_an_object_without_a_score_of_the_model_has_none(library: ctypes.CDLL) -> None:
    found, kept = scores(library, (0, 1, 7, TRACKED_ONLY), (0, 1, 8, math.nan), (0, 2, 7, 0.6))
    assert found == [None, None, 0.6]
    assert kept == 1


def test_tracks_and_cameras_do_not_share_scores(library: ctypes.CDLL) -> None:
    found, kept = scores(
        library,
        (0, 1, 7, 0.9),
        (1, 1, 7, TRACKED_ONLY),
        (0, 2, 8, TRACKED_ONLY),
        (1, 2, 7, 0.5),
        (0, 3, 7, TRACKED_ONLY),
    )
    assert found == [0.9, None, None, 0.5, 0.9]
    assert kept == 2


def test_without_tracking_nothing_is_remembered(library: ctypes.CDLL) -> None:
    found, kept = scores(library, (0, 1, UNTRACKED, 0.9), (0, 2, UNTRACKED, TRACKED_ONLY))
    assert found == [0.9, None]
    assert kept == 0


def test_a_track_that_is_gone_is_forgotten(library: ctypes.CDLL) -> None:
    # Shadow tracking: it comes back after a while.
    assert scores(library, (0, 1, 7, 0.9), (0, 101, 7, TRACKED_ONLY))[0] == [0.9, 0.9]
    assert scores(library, (0, 1, 7, 0.9), (0, 102, 7, TRACKED_ONLY))[0] == [0.9, None]
    # Being seen keeps it, also when the model looks at few pictures.
    seen = [(0, picture, 7, TRACKED_ONLY) for picture in range(2, 302)]
    assert scores(library, (0, 1, 7, 0.9), *seen)[0] == [0.9] * 301


def test_the_memory_does_not_grow(library: ctypes.CDLL) -> None:
    new_track_each_time = [(0, picture, picture, 0.9) for picture in range(20_000)]
    assert scores(library, *new_track_each_time)[1] == 101


def test_a_camera_that_starts_again_has_new_tracks(library: ctypes.CDLL) -> None:
    """Its pictures are counted from the beginning, and so may be its tracks."""
    assert scores(library, (0, 50, 7, 0.9), (0, 1, 7, TRACKED_ONLY))[0] == [0.9, None]
