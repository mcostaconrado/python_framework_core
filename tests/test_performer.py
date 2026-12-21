"""
The Performer State Machine (no database and no browser).
Covers: outcome of each item, status recorded only once, cleanup always runs, kill fallback,
exit codes, Ctrl+C, invalid queue items, the run summary and the end_process hook.
"""
from framework_core import BusinessRuleException, EndReason, ItemOutcome, QueueStatus
from framework_core.testing import FakeQueue
from rpa_core import InvalidQueueItemError


def system_error(item):
    raise RuntimeError("selector not found")


def business_error(item):
    raise BusinessRuleException("Invalid CPF")


def ctrl_c(item):
    raise KeyboardInterrupt


# ------------------------------------------------------------ state machine
def test_normal_run(run):
    summary, calls, _, queue = run()
    assert summary.exit_code == 0
    assert calls["process"] == [1, 2]
    assert [u.status for u in queue.status_updates] == [QueueStatus.SUCCESS, QueueStatus.SUCCESS]
    assert calls["init_apps"] == 1 and calls["close"] == 1
    assert queue.closed


def test_empty_queue(run):
    summary, calls, _, _ = run(items=[])
    assert summary.exit_code == 0 and calls["process"] == [] and calls["close"] == 1
    assert summary.end_reason == EndReason.QUEUE_EMPTY


def test_business_exception_does_not_restart_apps(run):
    summary, calls, _, queue = run(process_fn=business_error)
    assert summary.exit_code == 0
    assert all(u.is_business_exception for u in queue.status_updates)
    assert calls["init_apps"] == 1


def test_system_exception_restarts_apps_after_each_item(run):
    summary, calls, _, queue = run(process_fn=system_error)
    assert summary.exit_code == 0
    assert [u.is_business_exception for u in queue.status_updates] == [False, False]
    assert calls["init_apps"] == 3   # first INIT + 1 per System Exception
    assert calls["close"] == 3       # 2 after the exceptions + 1 at the end


def test_system_exception_is_retried_by_the_queue(run):
    attempts = []

    def fails_first_time(item):
        attempts.append(item.retry_count)
        if item.retry_count == 0:
            raise RuntimeError("page did not load")

    summary, calls, _, queue = run(items=[{"n": 1}], process_fn=fails_first_time, max_retries=1)
    assert attempts == [0, 1]
    assert [r.queue_status for r in summary.items] == [QueueStatus.RETRIED, QueueStatus.SUCCESS]
    assert summary.items[0].reference == summary.items[1].reference


def test_status_update_failure_does_not_reprocess_item(run):
    """The item succeeded but recording the status failed -> no retry, go to END."""
    summary, calls, log, _ = run(status_fails=True)
    assert summary.exit_code == 1
    assert calls["process"] == [1]
    assert "[SET TRANSACTION STATUS ERROR]" in log
    assert "Actual outcome=Success" in log and "IN_PROGRESS" in log
    assert summary.end_reason == EndReason.STATUS_NOT_RECORDED
    [item] = summary.items
    assert item.outcome == ItemOutcome.SUCCESS and item.needs_review and not item.status_recorded
    assert summary.errors[0].stage == "SET_TRANSACTION_STATUS"


def test_consecutive_system_exception_limit(run):
    summary, calls, log, _ = run(process_fn=system_error, max_consecutive=1)
    assert summary.exit_code == 1
    assert calls["process"] == [1]
    assert calls["close"] == 1                       # only the final close
    assert "Consecutive System Exceptions limit reached" in log
    assert "[WARNING] Item" not in log               # the item had its status recorded
    assert summary.end_reason == EndReason.CONSECUTIVE_SYSTEM_EXCEPTIONS


def test_close_failure_falls_back_to_kill_and_continues(run):
    summary, calls, log, _ = run(process_fn=system_error, close_fails=True, max_consecutive=5)
    assert summary.exit_code == 0
    assert calls["process"] == [1, 2]
    assert calls["kill"] == calls["close"] == 3
    assert "[CLOSE ERROR]" in log


def test_ctrl_c_leaves_item_in_progress_and_cleans_up(run):
    summary, calls, log, queue = run(process_fn=ctrl_c)
    assert summary.exit_code == 1
    assert queue.status_updates == []                # the item is not marked
    assert queue.status_of(1) == QueueStatus.IN_PROGRESS
    assert calls["close"] == 1
    assert "[INTERRUPTED]" in log and "[WARNING] Item ID=1" in log
    assert summary.end_reason == EndReason.INTERRUPTED
    assert [i.outcome for i in summary.items] == [ItemOutcome.INTERRUPTED]


def test_unexpected_error_is_caught_and_cleans_up(run, monkeypatch):
    import framework_core.performer as performer

    def broken(item):
        raise AttributeError("log context broken")  # outside the protected blocks

    monkeypatch.setattr(performer, "set_transaction", broken)
    summary, calls, log, _ = run()
    assert summary.exit_code == 1
    assert calls["close"] == 1
    assert "[UNEXPECTED ERROR] AttributeError: log context broken" in log
    assert summary.end_reason == EndReason.UNEXPECTED_ERROR
    # the item was taken but never processed: left IN_PROGRESS, reported for review
    assert [i.outcome for i in summary.items] == [ItemOutcome.INTERRUPTED]


def test_get_transaction_returning_garbage_is_not_left_as_current_item(run):
    class BrokenQueue(FakeQueue):
        def get_transaction_data(self):
            return object()  # no .id

    summary, _, log, _ = run(queue=BrokenQueue())
    assert summary.end_reason == EndReason.GET_TRANSACTION_ERROR
    assert "[LOG ERROR]" not in log and summary.items == []


def test_init_error_ends_run_with_exit_code_1(run):
    def init_fails(config, apps):
        raise RuntimeError("login failed")

    summary, calls, log, _ = run(init_fn=init_fails)
    assert summary.exit_code == 1
    assert calls["process"] == [] and calls["close"] == 1
    assert "[INIT ERROR] login failed" in log
    assert summary.end_reason == EndReason.INIT_ERROR
    assert summary.errors[0].stage == "INIT" and "login failed" in summary.errors[0].message


def test_get_transaction_error_ends_run(run):
    class DownQueue(FakeQueue):
        def get_transaction_data(self):
            raise ConnectionError("database unreachable")

    summary, _, log, _ = run(queue=DownQueue())
    assert summary.exit_code == 1
    assert "[GET TRANSACTION ERROR]" in log
    assert summary.end_reason == EndReason.GET_TRANSACTION_ERROR


# --------------------------------------------------------- invalid items (#8)
def test_invalid_item_is_reported_and_the_run_continues(run):
    invalid = InvalidQueueItemError(99, "REF-BAD", "Invalid queue item: JSONDecodeError: ...")
    summary, calls, log, _ = run(items=[invalid, {"n": 2}])
    assert summary.exit_code == 0
    assert calls["process"] == [1]                   # the valid item was still processed
    assert "[INVALID ITEM] ID=99 | Ref=REF-BAD" in log
    first = summary.items[0]
    assert first.outcome == ItemOutcome.INVALID_ITEM and first.queue_status == QueueStatus.FAILED
    assert summary.counts["invalid_item"] == 1 and summary.counts["success"] == 1


# ---------------------------------------------------------------- summary
def test_summary_has_one_result_per_item_with_errors(run):
    def mixed(item):
        if item.id == 2:
            raise BusinessRuleException("Invalid CPF")
        if item.id == 3:
            raise TimeoutError()  # empty message: the summary still says what happened (#7)

    summary, _, _, _ = run(items=[{"n": 1}, {"n": 2}, {"n": 3}], process_fn=mixed)
    assert [i.outcome for i in summary.items] == [
        ItemOutcome.SUCCESS, ItemOutcome.BUSINESS_EXCEPTION, ItemOutcome.SYSTEM_EXCEPTION]
    assert summary.items[1].error_message == "Invalid CPF"
    assert summary.items[2].error_type == "TimeoutError"
    assert summary.items[2].error_message == "TimeoutError"
    assert all(i.duration_seconds is not None for i in summary.items)
    assert summary.queue_name == "TEST_FAKE" and summary.run_id and summary.finished_at
    text = summary.text()
    assert "success 1" in text and "business 1" in text and "system 1" in text
    assert "Invalid CPF" in text


def test_summary_counts_and_needs_review_are_empty_for_clean_run(run):
    summary, _, _, _ = run()
    assert summary.counts == {"total": 2, "success": 2, "business_exception": 0,
                              "system_exception": 0, "invalid_item": 0, "needs_review": 0}


# ------------------------------------------------------------ end_process
def test_end_process_runs_after_the_items_and_before_close(run):
    received = {}

    def end(summary, config, apps):
        received.update(summary=summary, config=config, apps=apps)

    summary, calls, log, _ = run(end_fn=end)
    assert calls["order"] == ["init", "end", "close"]
    assert received["summary"] is summary
    assert received["summary"].finished_at is not None and received["summary"].exit_code == 0
    assert received["config"]["queue_name"] == "TEST_FAKE"
    assert "[END PROCESS] Running" in log


def test_end_process_can_use_the_open_applications(run):
    from helpers import open_fake_system
    seen = []
    summary, _, _, _ = run(init_fn=open_fake_system("portal"),
                           end_fn=lambda s, c, apps: seen.append(list(apps.systems)))
    assert seen == [["portal"]]


def test_end_process_runs_after_init_error_with_the_error(run):
    def init_fails(config, apps):
        raise RuntimeError("login failed")

    received = []
    summary, calls, _, _ = run(init_fn=init_fails, end_fn=lambda s, c, a: received.append(s))
    assert received and received[0].end_reason == EndReason.INIT_ERROR
    assert received[0].exit_code == 1


def test_end_process_error_gives_exit_code_1_and_still_closes(run):
    def end(summary, config, apps):
        raise RuntimeError("report e-mail failed")

    summary, calls, log, queue = run(end_fn=end)
    assert summary.exit_code == 1
    assert "[END PROCESS ERROR]" in log
    assert calls["close"] == 1 and queue.closed
    assert summary.errors[-1].stage == "END_PROCESS"
    # the items themselves were fine
    assert [u.status for u in queue.status_updates] == [QueueStatus.SUCCESS, QueueStatus.SUCCESS]


def test_end_process_is_skipped_after_ctrl_c(run):
    received = []
    summary, calls, _, _ = run(process_fn=ctrl_c, end_fn=lambda s, c, a: received.append(s))
    assert received == []
    assert calls["close"] == 1


def test_ctrl_c_inside_end_process_still_closes(run):
    def end(summary, config, apps):
        raise KeyboardInterrupt

    summary, calls, log, queue = run(end_fn=end)
    assert summary.exit_code == 1
    assert calls["close"] == 1 and queue.closed


def test_run_performer_returns_the_exit_code(tmp_path):
    from framework_core import run_performer

    def init(config, apps):
        raise RuntimeError("boom")

    code = run_performer(init, lambda *a: None, project_root=tmp_path, load_env_file=False,
                         settings={"queue_name": "TEST_FAKE", "max_consecutive_system_exceptions": 1},
                         queue_factory=lambda config: FakeQueue())
    assert code == 1


def test_missing_queue_name_is_an_init_error(tmp_path):
    """Without `settings`, the framework settings come from the environment (.env)."""
    from framework_core import perform
    summary = perform(lambda c, a: None, lambda *a: None, project_root=tmp_path, load_env_file=False,
                      queue_factory=lambda config: FakeQueue())
    assert summary.end_reason == EndReason.INIT_ERROR
    assert "'QUEUE_NAME' is not set" in summary.errors[0].message


def test_project_root_env_file_is_loaded(tmp_path):
    """The robot's .env in project_root is read (QUEUE_NAME comes from it)."""
    import os
    (tmp_path / ".env").write_text("QUEUE_NAME=TEST_FROM_ENV_FILE\n", encoding="utf-8")
    from framework_core import perform
    seen = {}

    def factory(config):
        seen["queue_name"] = config["queue_name"]
        return FakeQueue()

    try:
        perform(lambda c, a: None, lambda *a: None, project_root=tmp_path, queue_factory=factory)
    finally:
        os.environ.pop("QUEUE_NAME", None)  # set by load_dotenv: must not leak into other tests
    assert seen["queue_name"] == "TEST_FROM_ENV_FILE"
