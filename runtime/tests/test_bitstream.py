import base64

from nightglass_runtime.deepstream.bitstream import START, has_parameter_sets, parameter_sets

SPS, PPS, KEY = b"\x67\x42\x00\x1f", b"\x68\xce", b"\x65\x88\x80"


def test_parameter_sets_from_the_sdp() -> None:
    text = f"{base64.b64encode(SPS).decode()},{base64.b64encode(PPS).decode()}"
    assert parameter_sets("h264", {"sprop-parameter-sets": text}.get) == START + SPS + START + PPS
    h265: dict[str, str] = {"sprop-vps": "QAE=", "sprop-sps": "QgE=", "sprop-pps": "RAE="}
    assert parameter_sets("h265", lambda name: h265.get(name)) == b"".join(
        START + unit for unit in (b"\x40\x01", b"\x42\x01", b"\x44\x01")
    )


def test_missing_or_damaged_parameter_sets() -> None:
    assert parameter_sets("h264", lambda _name: None) == b""
    assert parameter_sets("h264", {"sprop-parameter-sets": "!!,Z0I=,"}.get) == START + b"\x67\x42"


def test_letters_that_are_no_base64() -> None:
    field = {"sprop-parameter-sets": "Z\u00e90I=,Z0I="}
    assert parameter_sets("h264", lambda name: field.get(name)) == START + b"\x67\x42"


def test_key_frames_with_and_without_them() -> None:
    assert has_parameter_sets("h264", START + SPS + START + PPS + START + KEY)
    assert has_parameter_sets("h264", b"\x00\x00\x01" + SPS)
    assert not has_parameter_sets("h264", START + KEY)
    assert has_parameter_sets("h265", START + b"\x40\x01" + START + b"\x42\x01")
    assert not has_parameter_sets("h265", START + b"\x26\x01")
