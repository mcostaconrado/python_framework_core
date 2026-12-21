"""
Settings (equivalent to InitAllSettings / Config.xlsx).

- Helpers that read .env values with validation and clear messages (env_required, env_int, ...).
  Robots use them for their own settings too.
- The robot's project root: .env, logs/ and screenshots/ are relative to the ROBOT's folder,
  never to this library. run_performer / run_dispatcher set it; robots rarely need to.
- load_framework_settings(): the framework's own settings.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Example value from .env.example: if it is still in .env, the setting was not filled in.
_PLACEHOLDER_PREFIX = "INSERT_HERE"

_project_root: Path | None = None


def set_project_root(path: str | Path) -> Path:
    """Sets the robot's root folder (where its .env lives). Returns it, resolved."""
    global _project_root
    _project_root = Path(path).resolve()
    return _project_root


def project_root() -> Path:
    """The robot's root folder; the current folder if none was set."""
    return _project_root or Path.cwd()


def load_env_file() -> None:
    """Loads the robot's .env. Variables already set in the environment win."""
    load_dotenv(project_root() / ".env")


def env_get(name: str) -> str | None:
    """Reads the environment variable. Empty or example values count as not set."""
    value = os.getenv(name)
    if value is None:
        return None
    value = value.strip()
    if not value or value.upper().startswith(_PLACEHOLDER_PREFIX):
        return None
    return value


def env_required(name: str) -> str:
    """Required setting: fails with a clear message if it is not in .env."""
    value = env_get(name)
    if value is None:
        raise ValueError(f"Required setting '{name}' is not set in .env.")
    return value


def env_optional(name: str, default: str | None = None) -> str | None:
    value = env_get(name)
    return default if value is None else value


def env_int(name: str, default: int, minimum: int) -> int:
    """Optional whole number, with a default and a minimum value."""
    raw = env_get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(
            f"Setting '{name}' must be a whole number (current value: '{raw}')."
        ) from None
    if value < minimum:
        raise ValueError(f"Setting '{name}' must be at least {minimum} (current value: {value}).")
    return value


def env_float(name: str, default: float, minimum: float) -> float:
    """Optional decimal number, with a default and a minimum value."""
    raw = env_get(name)
    if raw is None:
        return default
    try:
        value = float(raw.replace(",", "."))
    except ValueError:
        raise ValueError(
            f"Setting '{name}' must be a number (current value: '{raw}')."
        ) from None
    if value < minimum:
        raise ValueError(f"Setting '{name}' must be at least {minimum} (current value: {value}).")
    return value


def env_bool(name: str, default: bool) -> bool:
    """Optional true/false: accepts true/false, 1/0, yes/no."""
    raw = env_get(name)
    if raw is None:
        return default
    value = raw.lower()
    if value in ("true", "1", "yes", "y"):
        return True
    if value in ("false", "0", "no", "n"):
        return False
    raise ValueError(f"Setting '{name}' must be true or false (current value: '{raw}').")


def resolve_path(value: str | Path) -> Path:
    """Path from .env: absolute as is; relative, from the robot's root folder.
    (A scheduler may start the robot in C:\\Windows\\System32, so the current folder is not used.)"""
    path = Path(value)
    return path if path.is_absolute() else project_root() / path


def load_framework_settings() -> dict:
    """
    Equivalent to InitAllSettings.xaml: the framework's own settings.
    Fails right at INIT, with a clear message, if a setting is missing or invalid.

    Logging settings (LOG_*, PROCESS_NAME, RETENTION_DAYS) are read by framework_core.logger,
    which is set up before INIT. The retry limit is NOT here: it comes from the queue's
    MaxRetryNumber in dbo.QueueDefinitions (as in Orchestrator).
    Robot-specific settings are read by the robot itself with the helpers above.
    """
    return {
        "project_root": project_root(),
        "queue_name": env_required("QUEUE_NAME"),
        "worker_id": env_optional("WORKER_ID"),
        "max_consecutive_system_exceptions": env_int("MAX_CONSECUTIVE_SYSTEM_EXCEPTIONS", default=3, minimum=1),
        "status_update_attempts": env_int("STATUS_UPDATE_ATTEMPTS", default=3, minimum=1),
        "status_update_wait_seconds": env_float("STATUS_UPDATE_WAIT_SECONDS", default=2, minimum=0),
        "screenshot_dir": resolve_path(env_optional("SCREENSHOT_DIR", "screenshots")),
        "dispatcher_max_consecutive_failures": env_int("DISPATCHER_MAX_CONSECUTIVE_FAILURES", default=3, minimum=1),
    }
