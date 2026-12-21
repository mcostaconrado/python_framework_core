"""
Logging setup (equivalent to UiPath's Log Message + Add Log Fields).

Outputs:
- Console.
- A file, one per run, in LOG_DIR (local backup; works even without the database).
- The dbo.RobotLogs table in the database, if LOG_TO_DATABASE=true (via rpa_core.SqlLogHandler).

While an item is being processed, every log line automatically gets the item's ID and
Reference (like the ReFramework's logF_TransactionID fields etc.), including the lines
from the robot's own code.

Usage in any module of a robot:
    import logging
    log = logging.getLogger(__name__)
    log.info("message")           # Info
    log.warning("message")        # Warn
    log.error("message")          # Error
    log.exception("message")      # Error + stack trace (inside an except)
"""
import logging
import os
import re
import socket
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

from framework_core.settings import (
    env_bool, env_int, env_optional, load_env_file, project_root, resolve_path,
)

log = logging.getLogger(__name__)

_LINE_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(transaction)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_CLEANUP_SUFFIXES = {".log", ".png"}

# Current context, added to every log line by _ContextFilter.
_context: dict = {"queue_id": None, "queue_item_id": None, "reference": None}
_handlers: list[logging.Handler] = []
_run: dict = {}


class _ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.queue_id = _context["queue_id"]
        record.queue_item_id = _context["queue_item_id"]
        record.reference = _context["reference"]
        if record.queue_item_id is not None:
            record.transaction = f"ID={record.queue_item_id} Ref={record.reference}"
        else:
            record.transaction = "-"
        return True


def set_queue(queue_id: int | None) -> None:
    """Sets the queue in use (written with every log line in the database)."""
    _context["queue_id"] = queue_id


def set_transaction(transaction_item) -> None:
    """From here on, every log line carries this item's ID and Reference."""
    _context["queue_item_id"] = transaction_item.id
    _context["reference"] = transaction_item.reference


def clear_transaction() -> None:
    _context["queue_item_id"] = None
    _context["reference"] = None


def run_info() -> dict:
    """RunId, process name, worker id and log file of the current run (set by setup_logging)."""
    return dict(_run)


def _console_stream():
    """
    stdout that never fails on characters the console can't show (e.g. emoji).
    When the output goes to a file (e.g. Task Scheduler redirecting it), Windows would use
    cp1252: write UTF-8 instead. In an interactive console, keep its encoding and show '?'.
    """
    stream = sys.stdout
    try:
        if stream.isatty():
            stream.reconfigure(errors="replace")
        else:
            stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    return stream


def setup_logging(process_suffix: str | None = None, load_env: bool = True) -> uuid.UUID:
    """
    Sets up logging. Called at the start of a run, before INIT, so that even
    INIT errors are recorded. Never fails: invalid log settings produce a
    warning and fall back to the default value.

    process_suffix: appended to PROCESS_NAME (e.g. "Dispatcher" ->
    "My_Robot_Dispatcher"), to tell the Dispatcher and the Performer apart in the logs.
    load_env: load the robot's .env first (False in tests).

    Returns the run's RunId (equivalent to the Orchestrator Job ID).
    """
    if load_env:
        load_env_file()
    shutdown_logging()  # in case it was already set up earlier in the same process
    clear_transaction()
    set_queue(None)

    warnings: list[str] = []

    def safe(read, *args, default):
        try:
            return read(*args)
        except ValueError as e:
            warnings.append(f"{e} Using the default: {default}.")
            return default

    level_name = env_optional("LOG_LEVEL", "INFO").upper()
    level = logging.getLevelName(level_name)
    if not isinstance(level, int):
        warnings.append(f"Invalid LOG_LEVEL: '{level_name}'. Using INFO.")
        level = logging.INFO

    log_dir = resolve_path(env_optional("LOG_DIR", "logs"))
    screenshot_dir = resolve_path(env_optional("SCREENSHOT_DIR", "screenshots"))
    retention_days = safe(env_int, "RETENTION_DAYS", 30, 1, default=30)
    to_database = safe(env_bool, "LOG_TO_DATABASE", True, default=True)
    process_name = env_optional("PROCESS_NAME") or project_root().name
    if process_suffix:
        process_name = f"{process_name}_{process_suffix}"
    worker_id = env_optional("WORKER_ID") or f"{socket.gethostname()}-{os.getpid()}"
    run_id = uuid.uuid4()

    root = logging.getLogger()
    root.setLevel(level)
    formatter = logging.Formatter(_LINE_FORMAT, _DATE_FORMAT)
    context_filter = _ContextFilter()

    def add(handler: logging.Handler) -> None:
        handler.setFormatter(formatter)
        handler.addFilter(context_filter)
        root.addHandler(handler)
        _handlers.append(handler)

    # 1) Console
    add(logging.StreamHandler(_console_stream()))

    # 2) File (one per run)
    log_file = None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^\w\-]", "_", process_name)
        log_file = log_dir / f"{datetime.now():%Y-%m-%d_%H%M%S}_{safe_name}_{str(run_id)[:8]}.log"
        add(logging.FileHandler(log_file, encoding="utf-8"))
    except Exception as e:
        warnings.append(f"Could not create the log file in '{log_dir}': {e}")

    # 3) Database
    if to_database:
        try:
            from rpa_core import SqlLogHandler, build_connection_string
            add(SqlLogHandler(
                # Login timeout. (If the server can't be reached at all, Windows waits ~21 s
                # anyway; the handler never makes the robot wait for that: it writes in the
                # background and does not retry at shutdown while the database is failing.)
                conn_str=build_connection_string(timeout_seconds=15),
                run_id=run_id,
                process_name=process_name,
                worker_id=worker_id,
                retention_days=retention_days,
            ))
        except Exception as e:
            warnings.append(f"Database logging disabled for this run: {e}")

    _run.clear()
    _run.update(run_id=run_id, process_name=process_name, worker_id=worker_id, log_file=log_file)

    log.info(
        "Run started | RunId=%s | Process=%s | Worker=%s | File=%s | Database=%s",
        run_id, process_name, worker_id, log_file or "-",
        "yes" if any(type(h).__name__ == "SqlLogHandler" for h in _handlers) else "no",
    )
    driver = (env_optional("SQL_DRIVER", "SQL Server") or "").strip("{} ")
    if to_database and driver.lower() == "sql server":
        warnings.append(
            "SQL_DRIVER uses the legacy 'SQL Server' ODBC driver: datetime2 values come back as text "
            "and connection errors (e.g. firewall) show only as 'Login timeout'. "
            "Recommended: install 'ODBC Driver 18 for SQL Server' and update SQL_DRIVER in .env."
        )
    for warning in warnings:
        log.warning(warning)

    for folder in (log_dir, screenshot_dir):
        _delete_old_files(folder, retention_days, keep=log_file)

    return run_id


def shutdown_logging() -> None:
    """Writes whatever is pending (database included) and closes the log outputs."""
    root = logging.getLogger()
    while _handlers:
        handler = _handlers.pop()
        try:
            handler.flush()
            handler.close()
        except Exception as e:
            print(f"[Logger] Failed to close {type(handler).__name__}: {e}", file=sys.stderr)
        root.removeHandler(handler)


def _delete_old_files(folder: Path, days: int, keep: Path | None) -> None:
    """Retention (LGPD): deletes logs (.log) and screenshots (.png) older than `days` days."""
    if not folder.is_dir():
        return
    limit = time.time() - days * 86400
    deleted = 0
    for file in folder.iterdir():
        try:
            if (file.is_file() and file.suffix.lower() in _CLEANUP_SUFFIXES
                    and file != keep and file.stat().st_mtime < limit):
                file.unlink()
                deleted += 1
        except Exception as e:
            log.warning("Could not delete '%s': %s", file, e)
    if deleted:
        log.info("Retention: deleted %d file(s) older than %d days in '%s'.", deleted, days, folder)
