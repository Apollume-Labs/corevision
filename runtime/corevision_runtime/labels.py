"""Class names: one per line, in the order of the model's classes."""

import re
from pathlib import Path

from corevision_runtime.contract import Refused

BUILT_IN = Path(__file__).parent.parent / "labels" / "coco80.txt"
MAX_BYTES = 64 * 1024
MAX_CLASSES = 1000
MAX_NAME_BYTES = 127  # DeepStream keeps names in 128 bytes, with a zero at the end
_FILE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")


def read_labels(name: str | None, folder: Path) -> list[str]:
    """`name` comes from a user, so only a plain file directly in `folder` is opened."""
    if name is None:
        path = BUILT_IN
    else:
        path = folder / name
        if (
            not _FILE_NAME.fullmatch(name)
            or not path.is_file()
            # A link may point to another file in the folder, but not out of it.
            or path.resolve().parent != folder.resolve()
        ):
            raise Refused(
                422, "labels_not_found", "The labels file is not a file in the labels folder."
            )
    try:
        with path.open("rb") as file:
            data = file.read(MAX_BYTES + 1)
        text = data.decode("utf-8-sig")
    except OSError:
        raise Refused(422, "labels_not_found", "The labels file cannot be read.") from None
    except UnicodeDecodeError:
        raise Refused(422, "bad_labels", "The labels file is not UTF-8 text.") from None
    labels = [line.strip() for line in text.rstrip().split("\n")]
    if len(data) > MAX_BYTES or len(labels) > MAX_CLASSES:
        raise Refused(
            422, "bad_labels", f"The labels file has more than {MAX_CLASSES} lines or 64 kB."
        )
    # An empty line would move all later names to the wrong class.
    if not all(
        label and len(label.encode()) <= MAX_NAME_BYTES and label.isprintable() for label in labels
    ):
        raise Refused(
            422,
            "bad_labels",
            f"Each line of the labels file must be a name of 1 to {MAX_NAME_BYTES} bytes.",
        )
    return labels
