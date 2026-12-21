"""framework_core.testing: the kit robots use in their own test suites."""
import os

import pytest

from framework_core import BusinessRuleException, QueueStatus
from framework_core.testing import FakeQueue, make_item, run_robot
from rpa_core import InvalidQueueItemError


def test_make_item_looks_like_a_queue_item():
    item = make_item({"phone": "123"}, item_id=5)
    assert item.specific_content == {"phone": "123"}
    assert item.id == 5 and item.reference == "REF-5" and item.status == QueueStatus.IN_PROGRESS


def test_fake_queue_follows_the_queue_rules():
    queue = FakeQueue([{"n": 1}, {"n": 2}], max_retries=1)
    first = queue.get_transaction_data()
    # System Exception with retries left: RETRIED + a new copy at the end
    assert queue.set_transaction_status(first.id, QueueStatus.FAILED, "x") == QueueStatus.RETRIED
    # idempotent: the item is no longer IN_PROGRESS
    assert queue.set_transaction_status(first.id, QueueStatus.SUCCESS) == QueueStatus.RETRIED
    second = queue.get_transaction_data()
    assert queue.set_transaction_status(second.id, QueueStatus.FAILED, "bad", True) == QueueStatus.FAILED
    copy = queue.get_transaction_data()
    assert copy.reference == first.reference and copy.retry_count == 1
    assert queue.set_transaction_status(copy.id, QueueStatus.FAILED, "x") == QueueStatus.FAILED
    assert queue.get_transaction_data() is None


def test_fake_queue_add_item_rules():
    queue = FakeQueue()
    assert queue.add_item({"a": 1}, "R1", skip_if_reference_exists=True) is True
    assert queue.add_item({"a": 1}, "R1", skip_if_reference_exists=True) is False
    with pytest.raises(TypeError):
        queue.add_item({"a": object()}, "R2")   # not storable as JSON, like the real queue


def test_fake_queue_raises_invalid_items_in_turn():
    queue = FakeQueue([InvalidQueueItemError(9, "R9", "bad payload")])
    with pytest.raises(InvalidQueueItemError):
        queue.get_transaction_data()


def test_run_robot_end_to_end_and_environment_restored(monkeypatch):
    monkeypatch.setenv("LOG_DIR", "keep-me")
    monkeypatch.delenv("MY_ROBOT_SETTING", raising=False)
    seen = {}

    def process(item, config, apps):
        seen["setting"] = os.environ["MY_ROBOT_SETTING"]
        if item.specific_content["n"] == 2:
            raise BusinessRuleException("bad data")

    def end_process(summary, config, apps):
        seen["counts"] = summary.counts

    result = run_robot(lambda c, a: None, process, end_process, items=[{"n": 1}, {"n": 2}],
                       env={"MY_ROBOT_SETTING": "abc"})
    assert result.exit_code == 0
    assert seen["setting"] == "abc"
    assert seen["counts"]["success"] == 1 and seen["counts"]["business_exception"] == 1
    assert "bad data" in result.log
    assert result.queue.statuses() == {"REF-1": QueueStatus.SUCCESS, "REF-2": QueueStatus.FAILED}
    assert os.environ["LOG_DIR"] == "keep-me" and "MY_ROBOT_SETTING" not in os.environ


def test_run_robot_settings_override():
    def fails(item, config, apps):
        raise RuntimeError("boom")

    result = run_robot(lambda c, a: None, fails, items=[{}, {}],
                       settings={"max_consecutive_system_exceptions": 1})
    assert result.exit_code == 1 and len(result.summary.items) == 1
