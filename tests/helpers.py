"""Helper classes and functions used by the tests."""
import os
from pathlib import Path

from framework_core.app_context import SystemSession


def read_log() -> str:
    """Text of the run's log file (exactly one file expected in LOG_DIR)."""
    files = list(Path(os.environ["LOG_DIR"]).glob("*.log"))
    assert len(files) == 1, files
    return files[0].read_text(encoding="utf-8")


class FakePage:
    """Fake page: writes a minimal PNG to the requested path (or fails, if broken=True)."""
    def __init__(self, broken=False):
        self.broken = broken

    def screenshot(self, path, timeout):
        if self.broken:
            raise TimeoutError("page frozen")
        Path(path).write_bytes(b"\x89PNG fake")


class FakeContext:
    def close(self):
        pass


def open_fake_system(name="system_1", broken=False):
    """init function that registers a fake system in the AppContext."""
    def init(config, apps):
        apps.systems[name] = SystemSession(FakeContext(), FakePage(broken))
    return init


def queue_rows(queue, reference_like: str):
    """(Reference, Status, RetryCount, ErrorMessage, Payload) of the queue items matching the Reference."""
    import pyodbc
    with pyodbc.connect(queue.conn_str) as conn:
        return conn.cursor().execute(
            "SELECT Reference, Status, RetryCount, ErrorMessage, Payload FROM dbo.QueueItems "
            "WHERE QueueId = ? AND Reference LIKE ? ORDER BY Id",
            (queue.queue_id, reference_like),
        ).fetchall()
