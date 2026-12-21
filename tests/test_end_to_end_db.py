"""
Full flow on the real database: run_dispatcher adds items -> run_performer processes them ->
end_process receives the summary -> logs written to dbo.RobotLogs. Run with: pytest --run-db
Only the TEST_ queue is used. The test items are deleted at the end; the log rows are kept
(as in a real run).
"""
import re

import pyodbc
import pytest

from framework_core import BusinessRuleException, ItemOutcome, perform, run_dispatcher
from helpers import queue_rows
from rpa_core import QueueStatus, build_connection_string

pytestmark = pytest.mark.db


def test_dispatcher_then_performer_with_database_logs(db_env, test_queue, ref_prefix, tmp_path,
                                                       monkeypatch, capsys):
    monkeypatch.setenv("QUEUE_NAME", db_env)
    monkeypatch.setenv("LOG_TO_DATABASE", "true")
    monkeypatch.setenv("STATUS_UPDATE_WAIT_SECONDS", "0")

    # 1) Dispatcher: 2 valid rows and 1 invalid
    rows = [{"reference": f"{ref_prefix}-A", "message": "Hello A"},
            {"message": "no reference"},
            {"reference": f"{ref_prefix}-B", "message": "Hello B"}]
    options = dict(project_root=tmp_path, load_env_file=False)
    assert run_dispatcher(lambda config: rows, **options) == 1
    assert "added=2 | skipped=0 | failed=1" in capsys.readouterr().out

    # 2) Dispatcher again: nothing duplicated
    assert run_dispatcher(lambda config: rows, **options) == 1
    assert "added=0 | skipped=2 | failed=1" in capsys.readouterr().out
    assert len(queue_rows(test_queue, f"{ref_prefix}-%")) == 2

    # 3) Performer: item A succeeds, item B is a Business Exception. Only our items are
    #    processed: anything else in the test queue is left alone by the process function.
    def process(item, config, apps):
        if not (item.reference or "").startswith(ref_prefix):
            raise BusinessRuleException("Not an item of this test")
        if item.reference.endswith("-B"):
            raise BusinessRuleException("Invalid data for B")

    received = []
    summary = perform(lambda c, a: None, process, lambda s, c, a: received.append(s), **options)
    out = capsys.readouterr().out
    assert summary.exit_code == 0
    assert received == [summary]
    ours = [i for i in summary.items if (i.reference or "").startswith(ref_prefix)]
    assert [(i.reference[-1], i.outcome, i.queue_status) for i in ours] == [
        ("A", ItemOutcome.SUCCESS, QueueStatus.SUCCESS),
        ("B", ItemOutcome.BUSINESS_EXCEPTION, QueueStatus.FAILED),
    ]
    rows_db = queue_rows(test_queue, f"{ref_prefix}-%")
    assert [r.Status for r in rows_db] == [QueueStatus.SUCCESS, QueueStatus.FAILED]
    assert rows_db[1].ErrorMessage == "Invalid data for B"

    # 4) Performer logs in the database: every line, with queue and item on the item lines
    run_id = re.search(r"RunId=([0-9a-f\-]{36})", out).group(1)
    assert summary.run_id == run_id
    with pyodbc.connect(build_connection_string(timeout_seconds=60)) as conn:
        logs = conn.cursor().execute(
            "SELECT QueueId, QueueItemId, Reference, ProcessName FROM dbo.RobotLogs WHERE RunId = ? ORDER BY Id",
            run_id,
        ).fetchall()
    console_lines = [l for l in out.splitlines() if re.match(r"\d{4}-\d\d-\d\d ", l)]
    assert len(logs) == len(console_lines)
    assert all(r.ProcessName == "Test_Robot" for r in logs)
    assert any(r.QueueId == test_queue.queue_id for r in logs)
    item_logs = [r for r in logs if r.Reference and r.Reference.startswith(ref_prefix)]
    # A: PROCESS + status lines; B: PROCESS + business exception + status lines
    assert len(item_logs) == 5 and all(r.QueueItemId for r in item_logs)
