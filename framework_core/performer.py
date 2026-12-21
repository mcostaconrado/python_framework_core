"""
The Performer engine: equivalent to Main.xaml in the UiPath ReFramework.
State Machine: INIT -> GET_TRANSACTION -> PROCESS -> END.

A robot does not copy this file: its main.py calls

    sys.exit(run_performer(init_all_applications, process, end_process))

and writes only the three functions:
- init_all_applications(config, apps)    opens the systems (InitAllApplications.xaml)
- process(transaction_item, config, apps) handles one queue item (Process.xaml)
- end_process(summary, config, apps)      optional; runs once at the END state, before the
                                          applications are closed (e.g. send a report)
"""
import logging
import sys
from datetime import datetime
from enum import Enum, auto
from pathlib import Path
from typing import Callable

from framework_core.app_context import AppContext
from framework_core.applications import close_apps_safely
from framework_core.exceptions import BusinessRuleException, describe_error
from framework_core.logger import (
    clear_transaction, run_info, set_queue, set_transaction, setup_logging, shutdown_logging,
)
from framework_core.screenshots import take_screenshots
from framework_core.settings import (
    env_optional, load_framework_settings, resolve_path, set_project_root,
)
from framework_core.summary import EndReason, ItemOutcome, ItemResult, RunError, RunSummary
from framework_core.transaction_status import set_transaction_status
from rpa_core import InvalidQueueItemError, Queue, QueueItem, QueueStatus

log = logging.getLogger("framework_core.performer")

InitAllApplications = Callable[[dict, AppContext], None]
Process = Callable[[QueueItem, dict, AppContext], None]
EndProcess = Callable[[RunSummary, dict, AppContext], None]
QueueFactory = Callable[[dict], Queue]


class State(Enum):
    INIT = auto()
    GET_TRANSACTION = auto()
    PROCESS = auto()
    END = auto()


def default_queue_factory(config: dict) -> Queue:
    """Opens the queue named in QUEUE_NAME (connection settings SQL_* from .env)."""
    return Queue(queue_name=config["queue_name"], worker_id=config.get("worker_id"))


def default_project_root() -> Path:
    """Folder of the script that was started (the robot's main.py); else the current folder."""
    main_file = getattr(sys.modules.get("__main__"), "__file__", None)
    return Path(main_file).resolve().parent if main_file else Path.cwd()


def _screenshot_dir(config: dict | None) -> Path:
    """Screenshot folder; read from .env if the error happened before the config was loaded."""
    if config and config.get("screenshot_dir"):
        return Path(config["screenshot_dir"])
    return resolve_path(env_optional("SCREENSHOT_DIR", "screenshots"))


def _outcome(business_exception, system_exception) -> ItemOutcome:
    if business_exception is not None:
        return ItemOutcome.BUSINESS_EXCEPTION
    if system_exception is not None:
        return ItemOutcome.SYSTEM_EXCEPTION
    return ItemOutcome.SUCCESS


def run_performer(
    init_all_applications: InitAllApplications,
    process: Process,
    end_process: EndProcess | None = None,
    **options,
) -> int:
    """
    Runs the State Machine and returns the exit code: 0 = normal run (job "Successful"),
    1 = run stopped by an error (job "Faulted"). Options: see perform().
    """
    return perform(init_all_applications, process, end_process, **options).exit_code


def perform(
    init_all_applications: InitAllApplications,
    process: Process,
    end_process: EndProcess | None = None,
    *,
    project_root: str | Path | None = None,
    queue_factory: QueueFactory | None = None,
    settings: dict | None = None,
    load_env_file: bool = True,
) -> RunSummary:
    """
    Runs the State Machine and returns the run summary (summary.exit_code is the exit code).

    project_root:  the robot's folder (.env, logs/, screenshots/). Default: folder of main.py.
    queue_factory: builds the queue from the config (tests pass a fake queue).
    settings:      the framework settings; default: read from .env (load_framework_settings).
    load_env_file: load the robot's .env (False in tests).
    """
    root = set_project_root(project_root if project_root is not None else default_project_root())
    # First step: logging (console, file and database), so even INIT errors are recorded.
    setup_logging(load_env=load_env_file)
    info = run_info()

    summary = RunSummary(run_id=str(info.get("run_id")), process_name=info.get("process_name"))
    state = State.INIT
    config: dict | None = None
    queue: Queue | None = None
    # Live application objects (Playwright, browser, pages). Created here, once,
    # and filled in by init_all_applications at every INIT.
    apps = AppContext()
    # Item taken from the queue whose outcome is not in the summary yet
    transaction_item: QueueItem | None = None
    item_started_at: datetime | None = None
    item_screenshots: list[Path] = []

    consecutive_system_exceptions = 0
    exit_code = 0
    interrupted = False

    def run_error(stage: str, error: BaseException) -> None:
        summary.errors.append(RunError(stage, type(error).__name__, describe_error(error)))

    log.info("Starting Performer run...")

    try:
        while True:
            # --------------------------------------------------------------
            # STATE: INIT
            # --------------------------------------------------------------
            if state == State.INIT:
                log.info("[STATE] INIT")
                try:
                    if config is None:
                        config = dict(settings) if settings is not None else load_framework_settings()
                        config.setdefault("project_root", root)
                        summary.queue_name = config.get("queue_name")
                        queue = (queue_factory or default_queue_factory)(config)
                        set_queue(getattr(queue, "queue_id", None))

                    init_all_applications(config, apps)
                    state = State.GET_TRANSACTION

                except Exception as e:
                    log.exception("[INIT ERROR] %s", e)
                    take_screenshots(apps, _screenshot_dir(config), "INIT")
                    run_error("INIT", e)
                    summary.end_reason = EndReason.INIT_ERROR
                    exit_code = 1
                    state = State.END

            # --------------------------------------------------------------
            # STATE: GET TRANSACTION DATA
            # --------------------------------------------------------------
            elif state == State.GET_TRANSACTION:
                log.info("[STATE] GET TRANSACTION DATA")
                try:
                    next_item = queue.get_transaction_data()
                    if next_item is None:
                        log.info("No pending items in the queue. Going to END.")
                        summary.end_reason = EndReason.QUEUE_EMPTY
                        state = State.END
                    else:
                        log.info("Item retrieved: ID=%s | Ref=%s", next_item.id, next_item.reference)
                        transaction_item = next_item
                        item_started_at = datetime.now()
                        item_screenshots = []
                        state = State.PROCESS

                except InvalidQueueItemError as e:
                    # The queue already marked it Failed (no retry): its data is unusable.
                    # Not a reason to stop: move on to the next item.
                    log.error("[INVALID ITEM] ID=%s | Ref=%s | %s. Marked as Failed.",
                              e.item_id, e.reference, e.reason)
                    now = datetime.now()
                    summary.items.append(ItemResult(
                        item_id=e.item_id, reference=e.reference, outcome=ItemOutcome.INVALID_ITEM,
                        queue_status=QueueStatus.FAILED, error_type=type(e).__name__,
                        error_message=e.reason, started_at=now, finished_at=now,
                    ))

                except Exception as e:
                    log.exception("[GET TRANSACTION ERROR] %s", e)
                    run_error("GET_TRANSACTION", e)
                    summary.end_reason = EndReason.GET_TRANSACTION_ERROR
                    exit_code = 1
                    state = State.END

            # --------------------------------------------------------------
            # STATE: PROCESS TRANSACTION
            # --------------------------------------------------------------
            elif state == State.PROCESS:
                # From here on, every log line carries the item's ID and Reference
                set_transaction(transaction_item)
                log.info("[STATE] PROCESS TRANSACTION -> ID=%s", transaction_item.id)
                business_exception = None
                system_exception = None

                # 1) Only the business logic goes in this try (equivalent to Process.xaml)
                try:
                    process(transaction_item, config, apps)
                except BusinessRuleException as e:
                    log.error("[BUSINESS EXCEPTION] %s", describe_error(e))
                    business_exception = e
                except Exception as e:
                    log.exception("[SYSTEM EXCEPTION] %s", describe_error(e))
                    system_exception = e
                    # Before closing the applications, while the pages still exist
                    item_screenshots = take_screenshots(
                        apps, _screenshot_dir(config), f"ID{transaction_item.id}")

                outcome = _outcome(business_exception, system_exception)
                error = business_exception or system_exception
                result = ItemResult(
                    item_id=transaction_item.id, reference=transaction_item.reference,
                    outcome=outcome, queue_status=None,
                    error_type=type(error).__name__ if error is not None else None,
                    error_message=describe_error(error) if error is not None else None,
                    started_at=item_started_at, screenshots=item_screenshots,
                )

                # 2) Record the outcome once, with its own error handling.
                #    An error here must NOT be treated as a System Exception of the item,
                #    or the item would be processed again (e.g. a message sent twice).
                try:
                    result.queue_status = set_transaction_status(
                        queue=queue,
                        transaction_item=transaction_item,
                        config=config,
                        business_exception=business_exception,
                        system_exception=system_exception,
                    )
                except Exception as e:
                    log.exception(
                        "[SET TRANSACTION STATUS ERROR] ID=%s | Ref=%s | Actual outcome=%s | %s. "
                        "The item was left IN_PROGRESS and needs manual review.",
                        transaction_item.id, transaction_item.reference, outcome.value, e,
                    )
                    result.finished_at = datetime.now()
                    summary.items.append(result)
                    run_error("SET_TRANSACTION_STATUS", e)
                    summary.end_reason = EndReason.STATUS_NOT_RECORDED
                    transaction_item = None  # already in the summary
                    clear_transaction()
                    exit_code = 1
                    state = State.END
                    continue

                # Status recorded: no item is in progress anymore
                result.finished_at = datetime.now()
                summary.items.append(result)
                transaction_item = None
                clear_transaction()

                # 3) Choose the next state from the outcome of process()
                if system_exception is not None:
                    consecutive_system_exceptions += 1

                    if consecutive_system_exceptions >= config["max_consecutive_system_exceptions"]:
                        log.error("Consecutive System Exceptions limit reached. Going to END.")
                        summary.end_reason = EndReason.CONSECUTIVE_SYSTEM_EXCEPTIONS
                        exit_code = 1
                        state = State.END  # the finally block closes the applications
                    else:
                        close_apps_safely(config, apps)
                        state = State.INIT
                else:
                    consecutive_system_exceptions = 0
                    state = State.GET_TRANSACTION

            # --------------------------------------------------------------
            # STATE: END PROCESS
            # --------------------------------------------------------------
            elif state == State.END:
                log.info("[STATE] END PROCESS")
                break

    except KeyboardInterrupt:
        # Ctrl+C / stop signal: not a subclass of Exception, so it needs its own block
        log.warning("[INTERRUPTED] Run stopped by the user.")
        summary.end_reason = EndReason.INTERRUPTED
        interrupted = True
        exit_code = 1

    except Exception as e:
        # Any error not handled inside the State Machine
        log.exception("[UNEXPECTED ERROR] %s", describe_error(e))
        run_error("UNEXPECTED", e)
        summary.end_reason = EndReason.UNEXPECTED_ERROR
        exit_code = 1

    finally:
        # Always runs: normal end, unexpected error or Ctrl+C.
        # Each step has its own try: a failure must not prevent closing the applications.
        try:
            if transaction_item is not None:
                # The item was taken but its outcome never recorded. It stays IN_PROGRESS
                # on purpose (like a "Killed" job in Orchestrator): marking it as a
                # System Exception would trigger a retry and could repeat the action.
                log.warning(
                    "[WARNING] Item ID=%s | Ref=%s was left IN_PROGRESS and needs manual review.",
                    transaction_item.id, transaction_item.reference,
                )
                summary.items.append(ItemResult(
                    item_id=transaction_item.id, reference=transaction_item.reference,
                    outcome=ItemOutcome.INTERRUPTED, queue_status=None,
                    started_at=item_started_at, finished_at=datetime.now(),
                ))
                transaction_item = None
        except Exception as e:
            log.error("[LOG ERROR] %s", e)
        clear_transaction()

        summary.exit_code = exit_code
        summary.finished_at = datetime.now()

        # END PROCESS hook: before closing the applications (they may still be needed,
        # e.g. to send the report through a system that is already open).
        # Skipped after Ctrl+C: whoever stopped the robot wants it to stop now.
        if end_process is not None and not interrupted:
            try:
                log.info("[END PROCESS] Running the robot's end_process...")
                end_process(summary, config or {}, apps)
            except (Exception, KeyboardInterrupt) as e:
                log.exception("[END PROCESS ERROR] %s", describe_error(e))
                summary.errors.append(RunError("END_PROCESS", type(e).__name__, describe_error(e)))
                exit_code = summary.exit_code = 1

        close_apps_safely(config or {}, apps)
        if queue is not None:
            try:
                queue.close()  # closes the database connection
            except Exception as e:
                log.warning("[QUEUE CLOSE ERROR] %s", e)
        log.info("Run finished (exit code %s). %s", exit_code, summary.text().replace("\n", " || "))
        # Last: write pending logs (database included) and close the outputs.
        shutdown_logging()

    return summary
