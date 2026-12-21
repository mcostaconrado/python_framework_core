"""
The Dispatcher engine: reads the source data and adds the items to the queue (Add Queue Item).
Equivalent to the Dispatcher project in the ReFramework Dispatcher/Performer pattern.

A robot's dispatcher.py writes get_source_data (and optionally build_queue_item) and calls

    sys.exit(run_dispatcher(get_source_data, build_queue_item))

Items whose Reference already exists in the queue are skipped (Orchestrator's "Enforce unique
references"): running the dispatcher twice does not duplicate items.
"""
import logging
from pathlib import Path
from typing import Any, Callable, Iterable

from framework_core.exceptions import describe_error
from framework_core.logger import set_queue, setup_logging, shutdown_logging
from framework_core.performer import QueueFactory, default_project_root, default_queue_factory
from framework_core.settings import load_framework_settings, set_project_root

log = logging.getLogger("framework_core.dispatcher")

GetSourceData = Callable[[dict], Iterable[dict]]
BuildQueueItem = Callable[[dict], tuple[dict, str, int]]


def _clean_reference(value: Any) -> str:
    """Text reference. Excel turns 12345 into 12345.0: whole numbers lose the '.0'."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = "" if value is None else str(value).strip()
    if not text:
        raise ValueError("Row has no 'reference'.")
    return text


def _clean_priority(value: Any) -> int:
    """Priority 1 when the cell is empty; whole numbers only (2.0 from Excel is fine)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return 1
    number = float(value)
    if not number.is_integer():
        raise ValueError(f"Priority must be a whole number (got {value!r}).")
    return int(number)


def default_build_queue_item(row: dict) -> tuple[dict, str, int]:
    """
    Turns one source row into (payload, reference, priority).
    The row has a "reference" column (and optionally "priority"); everything else becomes the payload.
    Dates, Decimal and UUID values in the payload are fine (rpa_core stores them as JSON values).
    """
    reference = _clean_reference(row.get("reference"))
    priority = _clean_priority(row.get("priority"))
    payload = {key: value for key, value in row.items() if key not in ("reference", "priority")}
    return payload, reference, priority


def run_dispatcher(
    get_source_data: GetSourceData,
    build_queue_item: BuildQueueItem = default_build_queue_item,
    *,
    project_root: str | Path | None = None,
    queue_factory: QueueFactory | None = None,
    settings: dict | None = None,
    load_env_file: bool = True,
) -> int:
    """
    Adds every source row to the queue. Returns the exit code:
    0 = all rows ok; 1 = some row failed, the run stopped early or a general error.

    Each row is handled in its own try: one bad row does not stop the others. But if
    DISPATCHER_MAX_CONSECUTIVE_FAILURES rows in a row fail to be ADDED (e.g. the database
    is down), the run stops instead of trying every remaining row. Rows that fail in
    build_queue_item (bad data) do not count towards that limit.
    """
    set_project_root(project_root if project_root is not None else default_project_root())
    setup_logging(process_suffix="Dispatcher", load_env=load_env_file)
    added = skipped = failed = 0
    exit_code = 0
    queue = None

    try:
        log.info("Starting Dispatcher...")
        config = dict(settings) if settings is not None else load_framework_settings()
        max_failures = config.get("dispatcher_max_consecutive_failures", 3)
        queue = (queue_factory or default_queue_factory)(config)
        set_queue(getattr(queue, "queue_id", None))

        rows = get_source_data(config)
        log.info("Reading the source. Target queue: %s", config["queue_name"])

        consecutive_add_failures = 0
        number = 0
        for number, row in enumerate(rows, start=1):
            try:
                payload, reference, priority = build_queue_item(row)
            except Exception as e:
                failed += 1
                log.error("Row %d: invalid data, not added: %s", number, describe_error(e))
                continue

            try:
                if queue.add_item(payload=payload, reference=reference, priority=priority,
                                  skip_if_reference_exists=True):
                    added += 1
                    log.info("Row %d: item added | Ref=%s", number, reference)
                else:
                    skipped += 1
                    log.info("Row %d: Ref=%s already exists in the queue, skipped.", number, reference)
                consecutive_add_failures = 0
            except Exception as e:
                failed += 1
                consecutive_add_failures += 1
                log.error("Row %d: failed to add item | Ref=%s: %s", number, reference, describe_error(e))
                if consecutive_add_failures >= max_failures:
                    log.error(
                        "%d rows in a row failed to be added: stopping the Dispatcher "
                        "(rows after row %d were not read). Run it again once the problem is fixed: "
                        "rows already added will be skipped.", consecutive_add_failures, number,
                    )
                    exit_code = 1
                    break

        log.info("Rows read from the source: %d.", number)
        if failed:
            exit_code = 1

    except KeyboardInterrupt:
        log.warning("[INTERRUPTED] Dispatcher stopped by the user.")
        exit_code = 1
    except Exception as e:
        log.exception("[DISPATCHER ERROR] %s", describe_error(e))
        exit_code = 1
    finally:
        if queue is not None:
            try:
                queue.close()  # closes the database connection
            except Exception as e:
                log.warning("[QUEUE CLOSE ERROR] %s", e)
        log.info("Dispatcher finished | added=%d | skipped=%d | failed=%d | exit code %d",
                 added, skipped, failed, exit_code)
        shutdown_logging()

    return exit_code
