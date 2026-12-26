import json
import logging
import sys

import pytest

from app.core.camera_url import keep_stored_password, mask_url
from app.core.logging import JsonFormatter
from app.core.redact import mask_credentials

STORED = "rtsp://user:S3cretX@host:554/live?pwd=S3cretX"


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("rtsp://user:S3cretX@host/s", "rtsp://user:***@host/s"),
        ("RTSPS://user:S3@cretX@host/s", "RTSPS://user:***@host/s"),
        ("rtsp://:S3cretX@host/s", "rtsp://:***@host/s"),
        ("rtsp://user@host/s", "rtsp://user@host/s"),
        ("rtsp://host/a:b@c", "rtsp://host/a:b@c"),
        ("rtsp://host/?user=u&password=S3cretX&ch=1", "rtsp://host/?user=u&password=***&ch=1"),
        ("rtsp://host/user=u_password=S3cretX_ch=1", "rtsp://host/user=u_password=***"),
        ("a rtsp://u:x@h/1 b rtsp://u:y@h/2", "a rtsp://u:***@h/2"),
        ("nothing here", "nothing here"),
        ("http://user:S3cretX@host/s", "http://user:***@host/s"),
        ("saved rtsp://user:S3 cr/etX@host/s", "saved rtsp://user:***@host/s"),
        ("rtsp://u:x@h/1,rtsp://u:S3cretX@h/2", "rtsp://u:***@h/2"),
        ("rtsp://h/?password=ab/S3cretZ&c=1", "rtsp://h/?password=***&c=1"),
        ("rtsp://h/?pw=S3cretX", "rtsp://h/?pw=***"),
        ("rtsp://h/?secret=S3cretX", "rtsp://h/?secret=***"),
        ("rtsp://h/?passphrase=S3cretX", "rtsp://h/?passphrase=***"),
    ],
)
def test_mask_credentials(text: str, masked: str) -> None:
    assert mask_credentials(text) == masked


def test_masked_url_keeps_the_stored_password() -> None:
    assert keep_stored_password(mask_url(STORED), STORED) == STORED


def test_new_path_on_the_same_camera_keeps_the_stored_password() -> None:
    new = keep_stored_password("rtsp://user:***@host:554/other", STORED)
    assert new == "rtsp://user:S3cretX@host:554/other"


@pytest.mark.parametrize(
    "url",
    [
        "rtsp://user:***@elsewhere:554/live",
        "rtsp://other:***@host:554/live",
        "rtsp://user:***@host:555/live",
        "rtsp://user:***@host:554/other?pwd=***",
    ],
)
def test_stored_password_is_never_sent_to_another_address(url: str) -> None:
    with pytest.raises(ValueError, match="password"):
        keep_stored_password(url, STORED)


def test_url_without_mask_is_taken_as_is() -> None:
    assert keep_stored_password("rtsp://user:new@host/x", STORED) == "rtsp://user:new@host/x"


def test_log_lines_are_json_and_masked() -> None:
    try:
        raise RuntimeError("cannot open rtsp://user:S3cretX@host/s")
    except RuntimeError:
        record = logging.LogRecord(
            "app", logging.ERROR, __file__, 1, "failed %s", (STORED,), sys.exc_info()
        )
    record.pipeline_id = 7
    line = JsonFormatter().format(record)
    assert "\n" not in line
    assert "S3cretX" not in line
    entry = json.loads(line)
    assert entry["level"] == "ERROR"
    assert entry["pipeline_id"] == 7
    assert entry["time"].endswith("+00:00")
    assert "RuntimeError" in entry["exception"]
