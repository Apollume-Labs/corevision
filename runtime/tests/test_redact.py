import time

import pytest

from nightglass_runtime.redact import mask_credentials


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("nothing to hide, width=1280", "nothing to hide, width=1280"),
        ("rtspsrc user-id=admin user-pw=S3cret", "rtspsrc user-id=admin user-pw=***"),
        ("http://cam/?pwd%3DS3cret", "http://cam/?pwd%3D***"),
        ("http://cam/?u=a&p=S3cret", "http://cam/?u=a&p=***"),
        ("Authorization: Basic dTpTM2NyZXQ=", "Authorization: ***"),
        ('{"authorization": "Digest S3cret"}', '{"authorization": ***'),
        ("open rtsp://u:S3cret@cam/s failed", "open rtsp://***@cam/s failed"),
        ("rtsp://u:S3@/ c;ret@cam/s", "rtsp://***@cam/s"),
        ("rtsp://u%3aS3cret@cam/s", "rtsp://***@cam/s"),
        ("rtsp://a:S3cret@x rtsp://b:S3cret@y", "rtsp://***@y"),
        ("rtsp://cam/user=a_password=S3cret&c=1", "rtsp://cam/user=a_password=***&c=1"),
        ("one\nrtsp://u:S3cret@cam/s\nthree", "one\nrtsp://***@cam/s\nthree"),
    ],
)
def test_mask(text: str, expected: str) -> None:
    assert mask_credentials(text) == expected


@pytest.mark.parametrize(
    "part", ["x", "rtsp://h/pass", "a://", "a=", "authorization ", "@", "p.-%"]
)
@pytest.mark.parametrize("start", ["", "rtsp://h/"])
def test_long_lines_are_masked_quickly(start: str, part: str) -> None:
    text = start + part * (200_000 // len(part))
    began = time.perf_counter()
    mask_credentials(text)
    assert time.perf_counter() - began < 1
