"""Settings helpers, the framework settings and the robot's project root (no database)."""
import os

import pytest

from framework_core.settings import (
    env_bool, env_float, env_int, env_optional, env_required, load_env_file, load_framework_settings,
    project_root, resolve_path, set_project_root,
)


@pytest.fixture
def env(monkeypatch):
    """Returns a setter for environment variables (removed again after the test)."""
    def set_vars(**values):
        for key, value in values.items():
            monkeypatch.setenv(key, value)
    return set_vars


def test_defaults_with_only_queue_name(env, tmp_path):
    set_project_root(tmp_path)
    os.environ.pop("SCREENSHOT_DIR")
    env(QUEUE_NAME="Queue_X")
    config = load_framework_settings()
    assert config["queue_name"] == "Queue_X"
    assert config["worker_id"] is None
    assert config["max_consecutive_system_exceptions"] == 3
    assert config["status_update_attempts"] == 3
    assert config["status_update_wait_seconds"] == 2
    assert config["dispatcher_max_consecutive_failures"] == 3
    assert config["screenshot_dir"] == tmp_path / "screenshots"
    assert config["project_root"] == tmp_path
    assert "max_retry_number" not in config  # comes from the database (the queue's MaxRetryNumber)


@pytest.mark.parametrize("value", [None, "  ", "INSERT_HERE_QUEUE_NAME"])
def test_queue_name_missing_empty_or_placeholder(env, value):
    if value is not None:
        env(QUEUE_NAME=value)
    with pytest.raises(ValueError, match="'QUEUE_NAME' is not set"):
        load_framework_settings()


@pytest.mark.parametrize("name, value, message", [
    ("MAX_CONSECUTIVE_SYSTEM_EXCEPTIONS", "abc", "must be a whole number"),
    ("STATUS_UPDATE_ATTEMPTS", "0", "must be at least 1"),
    ("STATUS_UPDATE_WAIT_SECONDS", "-1", "must be at least 0"),
    ("STATUS_UPDATE_WAIT_SECONDS", "x", "must be a number"),
    ("DISPATCHER_MAX_CONSECUTIVE_FAILURES", "0", "must be at least 1"),
])
def test_invalid_numbers_name_the_setting(env, name, value, message):
    env(QUEUE_NAME="Queue_X", **{name: value})
    with pytest.raises(ValueError, match=f"'{name}' {message}"):
        load_framework_settings()


def test_comma_decimal_spaces_and_empty_worker_id(env):
    env(QUEUE_NAME="Queue_X", STATUS_UPDATE_WAIT_SECONDS=" 1,5 ", WORKER_ID="")
    config = load_framework_settings()
    assert config["status_update_wait_seconds"] == 1.5
    assert config["worker_id"] is None


@pytest.mark.parametrize("value, expected", [("true", True), ("YES", True), ("0", False), ("no", False)])
def test_env_bool(env, value, expected):
    env(X_BOOL=value)
    assert env_bool("X_BOOL", default=None) is expected


def test_env_bool_invalid(env):
    env(X_BOOL="maybe")
    with pytest.raises(ValueError, match="true or false"):
        env_bool("X_BOOL", default=True)


def test_robot_helpers(env):
    env(X_TEXT=" hello ", X_INT="5", X_FLOAT="2,5")
    assert env_required("X_TEXT") == "hello"
    assert env_optional("X_MISSING", "default") == "default"
    assert env_int("X_INT", default=1, minimum=1) == 5
    assert env_float("X_FLOAT", default=1, minimum=0) == 2.5
    with pytest.raises(ValueError, match="'X_MISSING' is not set"):
        env_required("X_MISSING")


def test_project_root_defaults_to_current_folder():
    assert project_root() == __import__("pathlib").Path.cwd()


def test_relative_paths_resolve_from_project_root(tmp_path):
    """A scheduler may start the robot in C:\\Windows\\System32: relative paths don't depend on that."""
    set_project_root(tmp_path)
    assert resolve_path("logs") == tmp_path / "logs"
    other = tmp_path.parent / "elsewhere"
    assert resolve_path(str(other)) == other


def test_env_file_is_read_from_project_root_and_environment_wins(tmp_path, env):
    (tmp_path / ".env").write_text("X_FROM_FILE=file\nX_BOTH=file\n", encoding="utf-8")
    env(X_BOTH="environment")
    set_project_root(tmp_path)
    try:
        load_env_file()
        assert os.environ["X_FROM_FILE"] == "file"
        assert os.environ["X_BOTH"] == "environment"
    finally:
        os.environ.pop("X_FROM_FILE", None)
