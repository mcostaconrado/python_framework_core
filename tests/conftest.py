"""
Shared test setup for framework_core.

- Unit tests (default): need no database, browser or .env.
- @pytest.mark.browser: need Edge. Run only with --run-browser.
- @pytest.mark.db: need the database and a TEST_QUEUE_NAME starting with "TEST_". Run only with --run-db.
  Settings come from the file in RPA_TEST_ENV_FILE (if set) or from .env at the repository root;
  variables already in the environment win. They are applied only for the duration of each test.
"""
import os
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

# Every variable the framework reads: removed before each test, so a value set by one
# test (or by the machine) never changes the result of another.
FRAMEWORK_VARS = (
    "QUEUE_NAME", "WORKER_ID", "MAX_CONSECUTIVE_SYSTEM_EXCEPTIONS", "STATUS_UPDATE_ATTEMPTS",
    "STATUS_UPDATE_WAIT_SECONDS", "SCREENSHOT_DIR", "DISPATCHER_MAX_CONSECUTIVE_FAILURES",
    "LOG_LEVEL", "LOG_DIR", "LOG_TO_DATABASE", "PROCESS_NAME", "RETENTION_DAYS", "TEST_QUEUE_NAME",
)


# -------------------------------------------------------------- options
def pytest_addoption(parser):
    parser.addoption("--run-browser", action="store_true", help="run the tests that use Edge")
    parser.addoption("--run-db", action="store_true", help="run the tests that use the database")


def pytest_collection_modifyitems(config, items):
    skip_browser = pytest.mark.skip(reason="browser test: use --run-browser")
    skip_db = pytest.mark.skip(reason="database test: use --run-db")
    for item in items:
        if "browser" in item.keywords and not config.getoption("--run-browser"):
            item.add_marker(skip_browser)
        if "db" in item.keywords and not config.getoption("--run-db"):
            item.add_marker(skip_db)


# ----------------------------------------------------- general isolation
@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """
    Every test: a clean environment, the project root in a temporary folder (so no .env is
    found), logs and screenshots there, no database logging and a fixed process name.
    At the end, closes any log outputs left open and forgets the project root.
    """
    import framework_core.settings as settings
    for key in list(os.environ):
        if key.startswith("SQL_") or key in FRAMEWORK_VARS:
            monkeypatch.delenv(key)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("SCREENSHOT_DIR", str(tmp_path / "screenshots"))
    monkeypatch.setenv("LOG_TO_DATABASE", "false")
    monkeypatch.setenv("PROCESS_NAME", "Test_Robot")
    monkeypatch.setattr(settings, "_project_root", None)
    yield tmp_path
    from framework_core.logger import shutdown_logging
    shutdown_logging()


# --------------------------------------------------------- engine runner
@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """
    Runs the Performer (framework_core.performer.perform) against a FakeQueue.
    Returns a function: run(**options) -> (summary, calls, console_output, queue).

    Options:
      items            payloads/QueueItems/InvalidQueueItemError for the queue (default: two items)
      process_fn       function(item) that simulates Process (default: success)
      init_fn          function(config, apps) run by init_all_applications
      end_fn           end_process(summary, config, apps); None = no end_process
      status_fails     the queue's set_transaction_status always fails
      close_fails      close_all_applications always fails
      max_consecutive  consecutive System Exceptions limit
      max_retries      the queue's MaxRetryNumber
      queue            a queue object to use instead of the FakeQueue
    """
    import framework_core.applications as applications
    from framework_core.performer import perform
    from framework_core.testing import FakeQueue

    real_close, real_kill = applications.close_all_applications, applications.kill_all_processes

    def run_(items=None, process_fn=lambda item: None, init_fn=None, end_fn=None, status_fails=False,
             close_fails=False, max_consecutive=3, max_retries=0, queue=None):
        calls = {"process": [], "init_apps": 0, "close": 0, "kill": 0, "order": []}

        class Queue(FakeQueue):
            def set_transaction_status(self, *args, **kwargs):
                if status_fails:
                    raise ConnectionError("database connection lost")
                return super().set_transaction_status(*args, **kwargs)

        if queue is None:
            queue = Queue([{"n": 1}, {"n": 2}] if items is None else items, max_retries=max_retries)

        def init_all_applications(config, apps):
            calls["init_apps"] += 1
            calls["order"].append("init")
            if init_fn:
                init_fn(config, apps)

        def process(item, config, apps):
            calls["process"].append(item.id)
            process_fn(item)

        def close(config, apps):
            calls["close"] += 1
            calls["order"].append("close")
            if close_fails:
                raise RuntimeError("browser not responding")
            real_close(config, apps)

        def kill(config, apps):
            calls["kill"] += 1
            real_kill(config, apps)

        end_process = None
        if end_fn is not None:
            def end_process(summary, config, apps):
                calls["order"].append("end")
                end_fn(summary, config, apps)

        monkeypatch.setattr(applications, "close_all_applications", close)
        monkeypatch.setattr(applications, "kill_all_processes", kill)

        settings = {
            "queue_name": "TEST_FAKE", "max_consecutive_system_exceptions": max_consecutive,
            "status_update_attempts": 1, "status_update_wait_seconds": 0,
            "screenshot_dir": Path(os.environ["SCREENSHOT_DIR"]),
        }
        capsys.readouterr()  # discard earlier output
        summary = perform(init_all_applications, process, end_process, project_root=tmp_path,
                          queue_factory=lambda config: queue, settings=settings, load_env_file=False)
        return summary, calls, capsys.readouterr().out, queue

    return run_


# ------------------------------------------------------------- database
@pytest.fixture(scope="session")
def db_settings() -> dict:
    """Reads SQL_* and TEST_QUEUE_NAME without changing os.environ. Only for @db tests."""
    from dotenv import dotenv_values
    env_file = Path(os.getenv("RPA_TEST_ENV_FILE") or REPO_ROOT / ".env")
    values = dotenv_values(env_file) if env_file.is_file() else {}
    settings = {k: v for k, v in values.items() if v and (k.startswith("SQL_") or k == "TEST_QUEUE_NAME")}
    for key, value in os.environ.items():
        if key.startswith("SQL_") or key == "TEST_QUEUE_NAME":
            settings[key] = value
    name = settings.get("TEST_QUEUE_NAME", "").strip()
    if not name:
        pytest.skip("set TEST_QUEUE_NAME (in .env, RPA_TEST_ENV_FILE or the environment) to run the database tests")
    if not name.startswith("TEST_"):
        pytest.fail(f"TEST_QUEUE_NAME='{name}' must start with 'TEST_' (protection against real queues)")
    return settings


@pytest.fixture
def db_env(db_settings, monkeypatch) -> str:
    """Applies the database settings for this test only. Returns the test queue name."""
    for key, value in db_settings.items():
        monkeypatch.setenv(key, value)
    return db_settings["TEST_QUEUE_NAME"]


@pytest.fixture
def test_queue(db_env):
    from rpa_core import Queue
    queue = Queue(queue_name=db_env, worker_id="pytest")
    yield queue
    queue.close()


@pytest.fixture
def ref_prefix(db_env):
    """Unique Reference prefix; every item with it is deleted from the test queue at the end."""
    import pyodbc
    from rpa_core import Queue
    prefix = f"PYTEST-{uuid.uuid4().hex[:8]}"
    yield prefix
    with Queue(queue_name=db_env) as queue, pyodbc.connect(queue.conn_str) as conn:
        conn.cursor().execute(
            "DELETE FROM dbo.QueueItems WHERE QueueId = ? AND Reference LIKE ?",
            (queue.queue_id, f"{prefix}%"),
        )
        conn.commit()
