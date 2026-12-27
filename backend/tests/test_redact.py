import json
import logging
import sys
import time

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
        ("rtsp://host/a:b@c", "rtsp://***:***@c"),
        ("rtsp://host/?user=u&password=S3cretX&ch=1", "rtsp://host/?user=u&password=***&ch=1"),
        ("rtsp://host/user=u_password=S3cretX_ch=1", "rtsp://host/user=u_password=***"),
        ("a rtsp://u:x@h/1 b rtsp://u:y@h/2", "a rtsp://u:***@h/2"),
        ("nothing here", "nothing here"),
        ("rtsp://h/?password=ab;S3cretB&c=1", "rtsp://h/?password=***&c=1"),
        ("rtsp://h/?psw=S3cretB", "rtsp://h/?psw=***"),
        ("rtsp://me@mail.com:S3cret@h/s", "rtsp://***:***@h/s"),
        ("rtsp://my name:S3cret@h/s", "rtsp://***:***@h/s"),
        ("rtsp://a/b:S3cret@h/s", "rtsp://***:***@h/s"),
        ("rtsp://u%3AS3cret@h/s", "rtsp://u:***@h/s"),
        ("rtsp://user;S3cret@h/s", "rtsp://***@h/s"),
        ("rtsp://h/?p=S3cret", "rtsp://h/?p=***"),
        ("rtsp://h/?password:S3cret&c=1", "rtsp://h/?password:***&c=1"),
        ("rtsp://h/?password=ab&S3cret", "rtsp://h/?password=***"),
        ("rtsp://keypad:554/live", "rtsp://keypad:554/live"),
        ("rtsp://h/map=1&zip=2", "rtsp://h/map=1&zip=2"),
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


@pytest.mark.parametrize("login", ["user;S3cret", "user,S3cret:x", "u%3AS3cret", "a.b-c:S3cret"])
def test_a_masked_user_name_works_for_editing_too(login: str) -> None:
    stored = f"rtsp://{login}@host/live"
    masked = mask_url(stored)
    assert "S3cret" not in masked
    assert keep_stored_password(masked, stored) == stored
    moved = masked.replace("/live", "/other")
    assert keep_stored_password(moved, stored) == f"rtsp://{login}@host/other"
    with pytest.raises(ValueError, match="password"):
        keep_stored_password(masked.replace("host", "elsewhere"), stored)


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


@pytest.mark.parametrize(
    ("url", "masked"),
    [
        ("rtsp://h/?password=ab;S3cretB", "rtsp://h/?password=***"),
        ("rtsp://h/?psw=S3cretB", "rtsp://h/?psw=***"),
        ("rtsp://u%3AS3cret@h/s", "rtsp://u:***@h/s"),
        ("rtsp://u%3as3cret@h/s", "rtsp://u:***@h/s"),
        ("rtsp://user;S3cret@h/s", "rtsp://***@h/s"),
        ("rtsp://user,S3cret@h/s", "rtsp://***@h/s"),
        ("rtsp://user%3bS3cret@h/s", "rtsp://***@h/s"),
        ("rtsp://user;S3cret:x@h/s", "rtsp://***:***@h/s"),
        ("rtsp://h/?p=S3cret&channel=1", "rtsp://h/?p=***&channel=1"),
        ("rtsp://h/?password:S3cret", "rtsp://h/?password:***"),
        ("rtsp://h/password:S3cret", "rtsp://h/password:***"),
        ("rtsp://h/?password%3DS3cret", "rtsp://h/?password%3D***"),
        ("rtsp://h/?password=ab&S3cret", "rtsp://h/?password=***"),
        ("rtsp://h/?password=ab&S3cret&c=1", "rtsp://h/?password=***&c=1"),
    ],
)
def test_mask_url(url: str, masked: str) -> None:
    assert mask_url(url) == masked
    assert keep_stored_password(masked, url) == url


def test_the_row_in_a_database_error_is_not_logged() -> None:
    """PostgreSQL shortens long values, so what is left of an address cannot be recognised."""
    try:
        try:
            raise ValueError(
                "null value\nDETAIL:  Failing row contains (1, rtsp://user:S3cretX...,\nS3cretY)."
            )
        except ValueError as cause:
            raise RuntimeError("wrapped\n[SQL: INSERT INTO cameras]") from cause
    except RuntimeError:
        info = sys.exc_info()
    record = logging.LogRecord("app", logging.ERROR, __file__, 1, "failed", (), info)
    line = JsonFormatter().format(record)
    assert "S3cret" not in line
    assert "null value" in line
    assert "INSERT INTO cameras" in line


@pytest.mark.parametrize(
    "text",
    [
        "a" * 200_000,
        "rtsp://user:password@camera/" + "a" * 200_000,
        "rtsp://camera/" + "pass" * 50_000,
        "rtsp://camera/" + "pass%3" * 30_000,
        "rtsp://camera/?" + "p&" * 100_000,
        "rtsp://camera/?key=a" + "&b" * 100_000,
        "a://" * 50_000,
        "rtsp://" + ":" * 200_000,
        "rtsp://camera/" + "%3a" * 70_000,
    ],
    ids=lambda text: text[:24],
)
def test_long_texts_do_not_hold_up_the_program(text: str) -> None:
    start = time.process_time()
    mask_credentials(text)
    assert time.process_time() - start < 1


def test_the_first_separator_counts() -> None:
    assert mask_credentials("rtsp://camera/pass%3dSECRET%3dmore") == "rtsp://camera/pass%3d***"


def test_a_value_that_holds_the_name_of_a_secret() -> None:
    assert mask_credentials("rtsp://camera/?p%3dS3cretXtokenS3cretY") == "rtsp://camera/?p%3d***"
