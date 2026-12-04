"""
Test logging configuration.
"""

import re
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from loguru import logger

from backend.app.core.logging import setup_logging
from backend.app.core.settings import Settings
from backend.app.main import create_app

SECRET = "c049-secret-value-91e4"
KEY = "c049-key-5d1e7a9b3f6c2e8a4b0d7f1a"
UA = "ua-marker-7d41"
ANSI_CODE = re.compile(r"\x1b\[[0-9;]*m")


def test_setup_logging_creates_log_directory(tmp_path, monkeypatch):
    """Test that logging setup creates logs directory."""
    # Change to temp directory
    monkeypatch.chdir(tmp_path)

    # Remove existing handlers
    logger.remove()

    setup_logging()

    log_dir = tmp_path / "logs"
    assert log_dir.exists()
    assert log_dir.is_dir()


def test_logging_configuration():
    """Test that logging is configured correctly."""
    # Remove all handlers
    logger.remove()

    setup_logging()

    # Logger should have handlers now
    # We can't easily count handlers with loguru, but we can test logging works
    try:
        logger.info("Test message")
        logger.error("Test error")
        assert True  # If no exception, logging works
    except Exception as e:
        pytest.fail(f"Logging failed: {e}")


def test_log_levels():
    """Test different log levels work."""
    logger.remove()
    setup_logging()

    # All these should work without exceptions
    logger.debug("Debug message")
    logger.info("Info message")
    logger.warning("Warning message")
    logger.error("Error message")

    # Should not raise exception
    assert True


# =============================================================================
# No secrets in tracebacks (#370, C049)
# =============================================================================


def _raise_with(api_key: str) -> None:
    raise RuntimeError("request failed", len(api_key))


def _log_failure() -> None:
    try:
        _raise_with(SECRET)
    except RuntimeError:
        logger.exception("Request failed")


def _outer_caller() -> None:
    _log_failure()


@pytest.fixture
def log_dir(tmp_path, monkeypatch):
    """Run the test in a temporary directory and remove the sinks it added."""
    monkeypatch.chdir(tmp_path)
    yield tmp_path / "logs"
    logger.remove()


def _read_logs(capsys, log_dir: Path) -> dict[str, str]:
    """Standard output (without colour codes) and every log file, by name."""
    logger.remove()  # closes the file sinks
    logs = {"stdout": ANSI_CODE.sub("", capsys.readouterr().out)}
    for path in sorted(log_dir.glob("*.log")):
        logs[path.name] = path.read_text()
    return logs


def _expected_sinks(debug: bool) -> set[str]:
    return {"stdout", "error.log"} | ({"debug.log"} if debug else set())


@pytest.mark.unit
@pytest.mark.parametrize("debug", [False, True], ids=["debug=False", "debug=True"])
def test_traceback_shows_no_variable_values(log_dir, capsys, debug):
    """A logged traceback shows the code lines but not the secret held in a variable."""
    setup_logging(Settings(_env_file=None, debug=debug, log_level="DEBUG"))

    _log_failure()

    logs = _read_logs(capsys, log_dir)
    assert set(logs) == _expected_sinks(debug)
    for name, text in logs.items():
        assert "raise RuntimeError" in text, name
        assert SECRET not in text, name


@pytest.mark.unit
@pytest.mark.parametrize("debug", [False, True], ids=["debug=False", "debug=True"])
def test_frames_above_the_handler_only_in_debug(log_dir, capsys, debug):
    """The frames above the one that caught the error are shown only with DEBUG=true."""
    setup_logging(Settings(_env_file=None, debug=debug))

    _outer_caller()

    error_log = _read_logs(capsys, log_dir)["error.log"]
    assert "in _log_failure" in error_log
    assert ("in _outer_caller" in error_log) is debug


@pytest.mark.unit
@pytest.mark.parametrize("debug", [False, True], ids=["debug=False", "debug=True"])
def test_failing_request_does_not_log_header_values(log_dir, capsys, debug):
    """A request that ends in a logged exception leaves no header value in any log."""
    app = create_app(Settings(_env_file=None, app_env="production", api_key=KEY, debug=debug))

    with (
        patch(
            "backend.app.api.routes.quiz.get_student_service",
            side_effect=RuntimeError("profile store unavailable"),
        ),
        # Entering the client runs the lifespan: setup_logging() and the startup messages.
        TestClient(app, raise_server_exceptions=False) as client,
    ):
        # loguru cuts every variable value at 128 characters. With httpx's default
        # headers the key would fall past that cut, so send only the headers below.
        client.headers.clear()
        response = client.get(
            "/api/v1/student/profile", headers={"X-API-Key": KEY, "User-Agent": UA}
        )

    assert response.status_code == 500
    logs = _read_logs(capsys, log_dir)
    assert set(logs) == _expected_sinks(debug)
    assert "Error getting student profile" in logs["error.log"]
    for name, text in logs.items():
        for marker in (KEY, KEY[:8], "Headers(", UA):
            assert marker not in text, (name, marker)


@pytest.mark.unit
def test_rejected_api_keys_stay_out_of_the_logs(log_dir, capsys):
    """A 401 logs that a key was missing or wrong, never the key that was sent.

    A mistyped key is often a real key from another deployment.
    """
    wrong_key = "c049-wrong-key-3b8f2d6a9e1c4f7b"
    app = create_app(Settings(_env_file=None, app_env="production", api_key=KEY))

    with TestClient(app) as client:
        missing = client.get("/api/v1/student/profile")
        wrong = client.get("/api/v1/student/profile", headers={"X-API-Key": wrong_key})

    assert missing.status_code == 401
    assert wrong.status_code == 401
    logs = _read_logs(capsys, log_dir)
    assert "Missing API key in request" in logs["stdout"]
    assert "Invalid API key attempt" in logs["stdout"]
    for name, text in logs.items():
        for marker in (wrong_key, wrong_key[:12], KEY, KEY[:8]):
            assert marker not in text, (name, marker)
