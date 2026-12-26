import pytest

from nightglass_runtime.redact import mask_credentials


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("no address, password=x stays", "no address, password=x stays"),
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
