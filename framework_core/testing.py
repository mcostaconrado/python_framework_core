"""
Testing kit for robots: test process(), end_process() and the whole run without a database,
a browser or a .env.

    from framework_core.testing import FakeQueue, make_item, run_robot

    def test_sends_message():
        result = run_robot(init_all_applications=fake_init, process=process,
                           items=[{"chat_name": "Team", "message_text": "Hi"}])
        assert result.exit_code == 0
        assert result.summary.counts["success"] == 1

FakeQueue follows the same rules as rpa_core.Queue: only IN_PROGRESS items change status;
a System Exception is retried (RETRIED + a new NEW copy) while retry_count < max_retries;
a Business Exception is never retried.
"""
import itertools
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from framework_core.summary import RunSummary
from rpa_core import InvalidQueueItemError, QueueItem, QueueStatus
from rpa_core.queue import _json_default


def make_item(
    specific_content: dict | None = None,
    *,
    item_id: int = 1,
    reference: str | None = None,
    retry_count: int = 0,
    queue_id: int = 1,
) -> QueueItem:
    """A queue item as process() receives it (IN_PROGRESS)."""
    return QueueItem(
        id=item_id, queue_id=queue_id, payload=dict(specific_content or {}),
        reference=reference if reference is not None else f"REF-{item_id}",
        status=QueueStatus.IN_PROGRESS, retry_count=retry_count,
    )


@dataclass
class StatusUpdate:
    item_id: int
    status: QueueStatus
    error_message: str | None
    is_business_exception: bool


class FakeQueue:
    """
    In-memory queue with the rpa_core.Queue methods the framework uses.

    items: payload dictionaries, QueueItem objects, or InvalidQueueItemError objects
           (raised by get_transaction_data in their turn, like an item whose payload is broken).
    max_retries: the queue's MaxRetryNumber.
    """

    def __init__(self, items: Iterable[Any] = (), max_retries: int = 0, queue_name: str = "TEST_FAKE"):
        self.queue_name = queue_name
        self.queue_id = 1
        self.max_retries = max_retries
        self._ids = itertools.count(1)
        self.pending: list[Any] = []
        self.items: dict[int, QueueItem] = {}        # every item, by id
        self.status_updates: list[StatusUpdate] = []
        self.added: list[QueueItem] = []             # items added with add_item
        self.closed = False
        for entry in items:
            self._push(entry)

    def _push(self, entry: Any) -> None:
        if isinstance(entry, InvalidQueueItemError):
            self.pending.append(entry)
            return
        if isinstance(entry, QueueItem):
            item = entry
            if item.id is None:
                item.id = next(self._ids)
        else:
            item_id = next(self._ids)
            item = make_item(entry, item_id=item_id)
            item.status = QueueStatus.NEW
        item.status = QueueStatus.NEW
        self.items[item.id] = item
        self.pending.append(item)

    # ---------------------------------------------------------- rpa_core.Queue API
    def get_transaction_data(self) -> QueueItem | None:
        if not self.pending:
            return None
        entry = self.pending.pop(0)
        if isinstance(entry, InvalidQueueItemError):
            raise entry
        entry.status = QueueStatus.IN_PROGRESS
        return entry

    def set_transaction_status(self, item_id, status, error_message=None, is_business_exception=False):
        status = QueueStatus(status)
        self.status_updates.append(StatusUpdate(item_id, status, error_message, is_business_exception))
        item = self.items[item_id]
        if item.status != QueueStatus.IN_PROGRESS:
            return item.status  # idempotent, like the real queue
        item.error_message = error_message
        if status == QueueStatus.FAILED and not is_business_exception and item.retry_count < self.max_retries:
            item.status = QueueStatus.RETRIED
            copy = QueueItem(id=next(self._ids), queue_id=item.queue_id, payload=dict(item.payload),
                             reference=item.reference, priority=item.priority,
                             retry_count=item.retry_count + 1)
            self._push(copy)
            return QueueStatus.RETRIED
        item.status = status
        return status

    def add_item(self, payload: dict, reference: str | None = None, priority: int = 1,
                 retry_count: int = 0, skip_if_reference_exists: bool = False) -> bool:
        # Same check as the real queue: the payload must be storable as JSON
        json.dumps(payload, ensure_ascii=False, default=_json_default)
        if skip_if_reference_exists:
            if not reference:
                raise ValueError("skip_if_reference_exists=True requires a Reference.")
            if any(i.reference == reference and i.status != QueueStatus.DELETED for i in self.items.values()):
                return False
        item = QueueItem(id=None, queue_id=self.queue_id, payload=dict(payload), reference=reference,
                         priority=priority, retry_count=retry_count)
        self._push(item)
        self.added.append(item)
        return True

    def close(self) -> None:
        self.closed = True

    # -------------------------------------------------------------- helpers
    def status_of(self, item_id: int) -> QueueStatus:
        return self.items[item_id].status

    def statuses(self) -> dict[str, QueueStatus]:
        """Final status by reference (the last copy of each reference wins)."""
        return {item.reference: item.status for item in self.items.values()}


@dataclass
class RunResult:
    exit_code: int
    summary: RunSummary
    queue: FakeQueue
    log: str = ""
    workdir: Path | None = None


_DEFAULT_SETTINGS = {
    "queue_name": "TEST_FAKE",
    "worker_id": "test-worker",
    "max_consecutive_system_exceptions": 3,
    "status_update_attempts": 1,
    "status_update_wait_seconds": 0,
    "dispatcher_max_consecutive_failures": 3,
}

_FRAMEWORK_ENV = ("LOG_TO_DATABASE", "LOG_DIR", "SCREENSHOT_DIR", "LOG_LEVEL", "PROCESS_NAME")


def run_robot(
    init_all_applications,
    process,
    end_process=None,
    *,
    items: Iterable[Any] = (),
    queue: FakeQueue | None = None,
    settings: dict | None = None,
    env: dict[str, str] | None = None,
    max_retries: int = 0,
    keep_files: bool = False,
) -> RunResult:
    """
    Runs the whole Performer (INIT -> GET_TRANSACTION -> PROCESS -> END) against a FakeQueue.

    No .env is loaded and nothing is written to the database. Logs and screenshots go to a
    temporary folder (deleted at the end unless keep_files=True). `env` sets environment
    variables for the run (e.g. the robot's own settings); they are restored afterwards.
    `settings` overrides the framework settings (e.g. {"max_consecutive_system_exceptions": 1}).
    """
    from framework_core.performer import perform

    queue = queue if queue is not None else FakeQueue(items, max_retries=max_retries)
    workdir = Path(tempfile.mkdtemp(prefix="framework_core_test_"))
    config = dict(_DEFAULT_SETTINGS, project_root=workdir, screenshot_dir=workdir / "screenshots")
    config.update(settings or {})

    run_env = {"LOG_TO_DATABASE": "false", "LOG_DIR": str(workdir / "logs"),
               "SCREENSHOT_DIR": str(workdir / "screenshots"), "LOG_LEVEL": "INFO"}
    run_env.update(env or {})
    saved = {name: os.environ.get(name) for name in set(run_env) | set(_FRAMEWORK_ENV)}
    try:
        for name in _FRAMEWORK_ENV:
            os.environ.pop(name, None)
        os.environ.update({k: str(v) for k, v in run_env.items()})
        summary = perform(
            init_all_applications, process, end_process,
            project_root=workdir, queue_factory=lambda _config: queue,
            settings=config, load_env_file=False,
        )
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    log_text = ""
    for file in sorted((workdir / "logs").glob("*.log")):
        log_text += file.read_text(encoding="utf-8")
    if not keep_files:
        shutil.rmtree(workdir, ignore_errors=True)
    return RunResult(summary.exit_code, summary, queue, log_text, workdir if keep_files else None)
