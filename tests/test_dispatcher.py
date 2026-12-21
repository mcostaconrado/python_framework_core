"""run_dispatcher with a fake queue (no database): payload, invalid rows, skipped items, circuit breaker."""
import datetime
import decimal

import pytest

from framework_core import default_build_queue_item, run_dispatcher
from framework_core.testing import FakeQueue

SETTINGS = {"queue_name": "TEST_Queue", "dispatcher_max_consecutive_failures": 3}


@pytest.fixture
def dispatch(tmp_path, capsys):
    def run(rows, queue=None, build=default_build_queue_item, settings=SETTINGS):
        queue = queue if queue is not None else FakeQueue()
        capsys.readouterr()
        code = run_dispatcher(lambda config: rows, build, project_root=tmp_path, load_env_file=False,
                              settings=settings, queue_factory=lambda config: queue)
        return code, queue, capsys.readouterr().out
    return run


class DownQueue(FakeQueue):
    """add_item always fails (e.g. the database went down)."""
    def __init__(self):
        super().__init__()
        self.attempts = 0

    def add_item(self, *args, **kwargs):
        self.attempts += 1
        raise ConnectionError("database unreachable")


# ------------------------------------------------------ build_queue_item (#4)
def test_build_queue_item_default():
    payload, reference, priority = default_build_queue_item(
        {"reference": " P-1 ", "name": "Ana", "priority": "2"})
    assert payload == {"name": "Ana"}       # reference/priority don't go into the payload
    assert reference == "P-1" and priority == 2


@pytest.mark.parametrize("row", [{"name": "no ref"}, {"reference": "  "}, {"reference": None}])
def test_build_queue_item_requires_reference(row):
    with pytest.raises(ValueError, match="no 'reference'"):
        default_build_queue_item(row)


@pytest.mark.parametrize("value, expected", [(12345.0, "12345"), (12345, "12345"), (1.5, "1.5")])
def test_excel_numbers_as_reference(value, expected):
    """Excel reads 12345 as 12345.0: the reference must stay "12345"."""
    assert default_build_queue_item({"reference": value})[1] == expected


@pytest.mark.parametrize("value, expected", [(None, 1), ("", 1), ("  ", 1), (2.0, 2), ("3", 3)])
def test_empty_or_excel_priority(value, expected):
    assert default_build_queue_item({"reference": "A", "priority": value})[2] == expected


def test_fractional_priority_is_refused():
    with pytest.raises(ValueError, match="whole number"):
        default_build_queue_item({"reference": "A", "priority": 1.5})


# -------------------------------------------------------------------- runs
def test_valid_and_invalid_rows(dispatch):
    code, queue, log = dispatch([
        {"reference": "A", "message": "Hello A"},
        {"name": "no reference"},
        {"reference": "B", "message": "Hello B"},
    ])
    assert code == 1                                   # one row failed
    assert [i.reference for i in queue.added] == ["A", "B"]
    assert queue.added[0].payload == {"message": "Hello A"}  # structured payload
    assert "Row 2: invalid data, not added" in log
    assert "added=2 | skipped=0 | failed=1" in log
    assert queue.closed


def test_repeated_reference_is_skipped(dispatch):
    code, queue, log = dispatch([{"reference": "A"}, {"reference": "A"}])
    assert code == 0
    assert len(queue.added) == 1
    assert "added=1 | skipped=1 | failed=0" in log


def test_excel_values_in_the_payload_are_accepted(dispatch):
    """#4: dates and Decimal values from Excel/databases go to the queue as they are."""
    row = {"reference": 10.0, "due": datetime.date(2026, 12, 21), "amount": decimal.Decimal("10.50"),
           "priority": None}
    code, queue, _ = dispatch([row])
    assert code == 0
    assert queue.added[0].reference == "10" and queue.added[0].priority == 1


def test_dispatcher_logs_under_its_own_process_name(dispatch):
    _, _, log = dispatch([])
    assert "Process=Test_Robot_Dispatcher" in log


def test_settings_error_gives_exit_code_1(tmp_path):
    """Without `settings`, QUEUE_NAME is required (not set in the test environment)."""
    code = run_dispatcher(lambda config: [], project_root=tmp_path, load_env_file=False,
                          queue_factory=lambda config: FakeQueue())
    assert code == 1


def test_source_error_gives_exit_code_1(dispatch, tmp_path, capsys):
    def broken_source(config):
        raise FileNotFoundError("input.xlsx")

    code = run_dispatcher(broken_source, project_root=tmp_path, load_env_file=False,
                          settings=SETTINGS, queue_factory=lambda config: FakeQueue())
    assert code == 1
    assert "[DISPATCHER ERROR] FileNotFoundError: input.xlsx" in capsys.readouterr().out


# ------------------------------------------------------ circuit breaker (#5)
def test_stops_after_consecutive_add_failures(dispatch):
    queue = DownQueue()
    rows = [{"reference": str(n)} for n in range(1, 101)]
    code, _, log = dispatch(rows, queue=queue)
    assert code == 1
    assert queue.attempts == 3                        # not 100
    assert "3 rows in a row failed to be added: stopping the Dispatcher" in log
    assert "added=0 | skipped=0 | failed=3" in log


def test_invalid_rows_do_not_trip_the_circuit_breaker(dispatch):
    rows = [{"name": "bad"}] * 5 + [{"reference": "A"}]
    code, queue, log = dispatch(rows)
    assert [i.reference for i in queue.added] == ["A"]
    assert "added=1 | skipped=0 | failed=5" in log


def test_a_success_resets_the_failure_count(dispatch):
    class FlakyQueue(FakeQueue):
        def add_item(self, payload, reference=None, **kwargs):
            if reference.startswith("bad"):
                raise ConnectionError("timeout")
            return super().add_item(payload, reference, **kwargs)

    rows = [{"reference": r} for r in ("bad1", "bad2", "ok1", "bad3", "bad4", "ok2")]
    code, queue, log = dispatch(rows, queue=FlakyQueue())
    assert [i.reference for i in queue.added] == ["ok1", "ok2"]
    assert "added=2 | skipped=0 | failed=4" in log


def test_rows_can_be_a_generator(dispatch):
    code, queue, log = dispatch(({"reference": str(n)} for n in range(3)))
    assert code == 0 and len(queue.added) == 3
    assert "Rows read from the source: 3." in log
