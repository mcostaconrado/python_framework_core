"""
Run summary passed to the robot's end_process (the "after the transactions" module).

Built in memory by the engine during the run, so it is available even when the database
is down. It covers only the items THIS run processed (not other robots on the same queue).
There is one entry per attempt: an item retried by the queue (RETRIED) appears again,
with a new ID and the same Reference, when its copy is processed in the same run.
Error messages can contain personal data: think about LGPD before sending them anywhere.
"""
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path

from rpa_core import QueueStatus


class ItemOutcome(str, Enum):
    """What happened to an item in this run."""
    SUCCESS = "Success"
    BUSINESS_EXCEPTION = "BusinessException"
    SYSTEM_EXCEPTION = "SystemException"
    INVALID_ITEM = "InvalidItem"          # could not be loaded from the queue; marked Failed
    INTERRUPTED = "Interrupted"           # the run stopped in the middle of the item


class EndReason(str, Enum):
    """Why the run ended."""
    QUEUE_EMPTY = "QueueEmpty"
    INIT_ERROR = "InitError"
    GET_TRANSACTION_ERROR = "GetTransactionError"
    CONSECUTIVE_SYSTEM_EXCEPTIONS = "ConsecutiveSystemExceptions"
    STATUS_NOT_RECORDED = "StatusNotRecorded"
    UNEXPECTED_ERROR = "UnexpectedError"
    INTERRUPTED = "Interrupted"


@dataclass
class ItemResult:
    item_id: int | None
    reference: str | None
    outcome: ItemOutcome
    # Status recorded in the queue (SUCCESS, FAILED or RETRIED). None when it could not be
    # recorded: the item is still IN_PROGRESS and needs manual review.
    queue_status: QueueStatus | None
    error_type: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    screenshots: list[Path] = field(default_factory=list)

    @property
    def status_recorded(self) -> bool:
        return self.queue_status is not None

    @property
    def needs_review(self) -> bool:
        """Left IN_PROGRESS: nobody knows for sure whether the action happened."""
        return self.queue_status is None

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at and self.finished_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None


@dataclass
class RunError:
    """An error that affected the whole run (not a single item)."""
    stage: str          # INIT, GET_TRANSACTION, SET_TRANSACTION_STATUS or UNEXPECTED
    error_type: str
    message: str
    at: datetime = field(default_factory=datetime.now)


@dataclass
class RunSummary:
    run_id: str | None
    process_name: str | None
    queue_name: str | None = None
    started_at: datetime = field(default_factory=datetime.now)
    finished_at: datetime | None = None
    exit_code: int = 0
    end_reason: EndReason | None = None
    items: list[ItemResult] = field(default_factory=list)
    errors: list[RunError] = field(default_factory=list)

    def _with(self, outcome: ItemOutcome) -> list[ItemResult]:
        return [item for item in self.items if item.outcome == outcome]

    @property
    def successes(self) -> list[ItemResult]:
        return self._with(ItemOutcome.SUCCESS)

    @property
    def business_exceptions(self) -> list[ItemResult]:
        return self._with(ItemOutcome.BUSINESS_EXCEPTION)

    @property
    def system_exceptions(self) -> list[ItemResult]:
        return self._with(ItemOutcome.SYSTEM_EXCEPTION)

    @property
    def invalid_items(self) -> list[ItemResult]:
        return self._with(ItemOutcome.INVALID_ITEM)

    @property
    def needs_review(self) -> list[ItemResult]:
        """Items left IN_PROGRESS (status not recorded or run interrupted mid-item)."""
        return [item for item in self.items if item.needs_review]

    @property
    def counts(self) -> dict[str, int]:
        return {
            "total": len(self.items),
            "success": len(self.successes),
            "business_exception": len(self.business_exceptions),
            "system_exception": len(self.system_exceptions),
            "invalid_item": len(self.invalid_items),
            "needs_review": len(self.needs_review),
        }

    @property
    def duration_seconds(self) -> float | None:
        if self.finished_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None

    def text(self, max_errors: int = 10) -> str:
        """Short human-readable summary (for a log line, an e-mail or a chat message)."""
        c = self.counts
        lines = [
            f"Run {self.process_name or ''} ({self.end_reason.value if self.end_reason else 'running'}, "
            f"exit code {self.exit_code})",
            f"Items: {c['total']} | success {c['success']} | business {c['business_exception']} | "
            f"system {c['system_exception']} | invalid {c['invalid_item']} | needs review {c['needs_review']}",
        ]
        problems = [i for i in self.items if i.outcome != ItemOutcome.SUCCESS or i.needs_review]
        for item in problems[:max_errors]:
            status = item.queue_status.name if item.queue_status is not None else "IN_PROGRESS (review)"
            lines.append(f"- ID={item.item_id} Ref={item.reference}: {item.outcome.value} -> {status}"
                         + (f" | {item.error_message}" if item.error_message else ""))
        if len(problems) > max_errors:
            lines.append(f"- ... and {len(problems) - max_errors} more")
        for error in self.errors:
            lines.append(f"- {error.stage} error: {error.message}")
        return "\n".join(lines)
