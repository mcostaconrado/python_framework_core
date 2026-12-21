"""Logging (file, item context, stack trace, retention, console encoding) and screenshots (no browser)."""
import os
import subprocess
import sys
import time
from pathlib import Path

from framework_core import BusinessRuleException
from helpers import open_fake_system, read_log


def process_fn(item):
    if item.id == 1:
        raise RuntimeError("selector not found")
    if item.id == 2:
        # Accented name: checks that the log file is UTF-8 (real data has accents).
        raise BusinessRuleException("Invalid CPF for José")


def run_two_items(run):
    """Item 1: System Exception. Item 2: Business Exception."""
    return run(process_fn=process_fn, init_fn=open_fake_system())


def test_log_file_created_with_run_id_and_accents(run):
    run_two_items(run)
    log = read_log()
    assert "Run started" in log and "RunId=" in log and "Process=Test_Robot" in log
    assert "Invalid CPF for José" in log  # UTF-8


def test_process_name_defaults_to_the_robot_folder(run, monkeypatch, tmp_path):
    monkeypatch.delenv("PROCESS_NAME")
    summary, _, _, _ = run(items=[])
    assert summary.process_name == tmp_path.name
    assert f"Process={tmp_path.name}" in read_log()


def test_item_id_and_reference_on_item_lines(run):
    run_two_items(run)
    lines = read_log().splitlines()
    assert any("ID=1 Ref=REF-1" in l and "[SYSTEM EXCEPTION]" in l for l in lines)
    assert any("ID=2 Ref=REF-2" in l and "[BUSINESS EXCEPTION]" in l for l in lines)
    assert any("| - |" in l and "Run finished" in l for l in lines)  # outside an item: no ID


def test_stack_trace_only_for_system_exception(run):
    run_two_items(run)
    log = read_log()
    assert "RuntimeError: selector not found" in log
    assert log.count("Traceback (most recent call last)") == 1
    assert any("| ERROR" in l and "[BUSINESS EXCEPTION]" in l for l in log.splitlines())


def test_screenshot_on_system_exception_only(run):
    summary, _, _, _ = run_two_items(run)
    shots = Path(os.environ["SCREENSHOT_DIR"])
    taken = list(shots.glob("*_ID1_system_1.png"))
    assert len(taken) == 1
    assert str(taken[0]) in read_log()             # the log points to the image
    assert not list(shots.glob("*_ID2_*.png"))     # Business Exception: no screenshot
    assert summary.items[0].screenshots == taken   # and the summary too


def test_screenshot_on_init_error(run):
    def init_fails(config, apps):
        open_fake_system()(config, apps)
        raise RuntimeError("login failed")

    summary, _, _, _ = run(init_fn=init_fails)
    assert summary.exit_code == 1
    assert len(list(Path(os.environ["SCREENSHOT_DIR"]).glob("*_INIT_system_1.png"))) == 1


def test_failing_screenshot_does_not_break_the_run(run):
    def fails(item):
        raise RuntimeError("selector not found")

    summary, _, _, _ = run(items=[{"n": 1}], process_fn=fails,
                           init_fn=open_fake_system("frozen_system", broken=True))
    log = read_log()
    assert any("| WARNING" in l and "Screenshot failed" in l and "page frozen" in l for l in log.splitlines())
    assert "Run finished (exit code 0)" in log


def test_retention_deletes_only_old_logs_and_screenshots(run):
    log_dir, shot_dir = Path(os.environ["LOG_DIR"]), Path(os.environ["SCREENSHOT_DIR"])
    log_dir.mkdir(parents=True)
    shot_dir.mkdir(parents=True)
    old = time.time() - 40 * 86400
    for f in (log_dir / "old.log", shot_dir / "old.png", shot_dir / "old_notes.txt", shot_dir / "recent.png"):
        f.write_text("x")
    for f in (log_dir / "old.log", shot_dir / "old.png", shot_dir / "old_notes.txt"):
        os.utime(f, (old, old))

    run(items=[])

    assert not (log_dir / "old.log").exists()
    assert not (shot_dir / "old.png").exists()
    assert (shot_dir / "old_notes.txt").exists()   # other file types are kept
    assert (shot_dir / "recent.png").exists()      # recent files are kept
    assert "Retention:" in "".join(p.read_text(encoding="utf-8") for p in log_dir.glob("*.log"))


def test_old_odbc_driver_warning_when_logging_to_database(monkeypatch):
    from framework_core.logger import setup_logging, shutdown_logging
    monkeypatch.setenv("SQL_DRIVER", "SQL Server")
    monkeypatch.setenv("LOG_TO_DATABASE", "true")
    # no SQL_SERVER etc.: the database handler is not created, but the driver warning still applies
    setup_logging(load_env=False)
    shutdown_logging()
    log = read_log()
    assert "legacy 'SQL Server' ODBC driver" in log
    assert "Database logging disabled for this run" in log


def test_no_driver_warning_with_new_driver(run, monkeypatch):
    monkeypatch.setenv("SQL_DRIVER", "ODBC Driver 18 for SQL Server")
    run(items=[])
    assert "legacy 'SQL Server' ODBC driver" not in read_log()


def test_invalid_log_settings_fall_back_to_defaults(run, monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "VERBOSE")
    monkeypatch.setenv("RETENTION_DAYS", "abc")
    summary, _, _, _ = run(items=[])
    log = read_log()
    assert summary.exit_code == 0
    assert "Invalid LOG_LEVEL: 'VERBOSE'. Using INFO." in log
    assert "'RETENTION_DAYS' must be a whole number" in log


def test_console_output_redirected_to_a_file_accepts_emoji(tmp_path):
    """#6: with stdout redirected (e.g. Task Scheduler), Windows used cp1252 and emoji crashed the log."""
    script = (
        "import logging\n"
        "from framework_core.logger import setup_logging, shutdown_logging\n"
        "setup_logging(load_env=False)\n"
        "logging.getLogger('robot').info('Message sent \\U0001F600 to José')\n"
        "shutdown_logging()\n"
    )
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, env=env,
                            cwd=tmp_path, timeout=60)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert "UnicodeEncodeError" not in result.stderr.decode("utf-8", "replace")
    assert "Message sent \U0001F600 to José" in result.stdout.decode("utf-8")
