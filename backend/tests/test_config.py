import pytest

from app.core.config import load_settings

URL = "postgresql://user:S3cretX@localhost/db"


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    settings = load_settings()
    assert settings.sql_echo is False
    assert settings.api_docs is False
    assert settings.triton_url == "triton:8001"
    assert "S3cretX" not in repr(settings)


@pytest.mark.parametrize("value", [None, "", "mysql://user:S3cretX@localhost/db", "S3cretX"])
def test_bad_database_url_stops_startup_and_names_the_variable(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    if value is not None:
        monkeypatch.setenv("DATABASE_URL", value)
    with pytest.raises(SystemExit) as error:
        load_settings()
    assert "DATABASE_URL" in str(error.value)
    assert "S3cretX" not in str(error.value)


@pytest.mark.parametrize(
    "password", ["S3@cretX", "@cretX", "S3@", "S@3/cretX", "S@3?cretX", "S@3:1"]
)
def test_an_at_sign_in_the_database_password_is_refused_and_not_shown(
    monkeypatch: pytest.MonkeyPatch, password: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"postgresql://nightglass:{password}@postgres:5432/db")
    with pytest.raises(SystemExit, match="POSTGRES_PASSWORD") as error:
        load_settings()
    assert "DATABASE_URL" in str(error.value)
    assert not any(part in str(error.value) for part in ("S3", "cretX", "S@", "@3"))


@pytest.mark.parametrize("login", ["user:S3%40cretX", "user@server:S3cretX", "user", "user:a:b/c"])
def test_other_logins_in_the_database_url_are_accepted(
    monkeypatch: pytest.MonkeyPatch, login: str
) -> None:
    url = f"postgresql://{login}@localhost:5432/db"
    monkeypatch.setenv("DATABASE_URL", url)
    assert load_settings().database_url.get_secret_value() == url


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TRITON_GRPC_PORT", "abc"),
        ("LOG_LEVEL", "LOUD"),
        ("CAMERA_ALLOWED_NETWORKS", "10.0.0.0/99"),
        ("CAMERA_CHECK_TIMEOUT_SECONDS", "60"),
        ("OUTPUT_RTSP_PORT_MIN", "80"),
    ],
)
def test_invalid_value_names_the_variable(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit) as error:
        load_settings()
    assert name in str(error.value)
    assert "S3cretX" not in str(error.value)


def test_port_range_must_not_be_reversed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("OUTPUT_RTSP_PORT_MIN", "9000")
    monkeypatch.setenv("OUTPUT_RTSP_PORT_MAX", "8999")
    with pytest.raises(SystemExit, match="OUTPUT_RTSP_PORT_MIN"):
        load_settings()
