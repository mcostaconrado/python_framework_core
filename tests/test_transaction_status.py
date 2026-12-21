"""set_transaction_status and describe_error: arguments, retries and error text (no database)."""
import pytest

import framework_core.transaction_status as sts
from framework_core import BusinessRuleException, describe_error
from framework_core.testing import make_item
from rpa_core import QueueStatus

CONFIG = {"status_update_attempts": 3, "status_update_wait_seconds": 2}


class FlakyQueue:
    """Fails the first `fail_times` calls, then returns `result`."""
    def __init__(self, fail_times=0, result=QueueStatus.SUCCESS):
        self.fail_times, self.result, self.calls = fail_times, result, []

    def set_transaction_status(self, item_id, status, error_message=None, is_business_exception=False):
        self.calls.append((item_id, status, error_message, is_business_exception))
        if len(self.calls) <= self.fail_times:
            raise ConnectionError("connection lost")
        return self.result


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    waits = []
    monkeypatch.setattr(sts.time, "sleep", waits.append)
    return waits


def test_retries_until_success(no_sleep):
    queue = FlakyQueue(fail_times=2)
    assert sts.set_transaction_status(queue, make_item(item_id=7), CONFIG) == QueueStatus.SUCCESS
    assert len(queue.calls) == 3
    assert no_sleep == [2, 4]  # growing wait: 2s, then 4s


def test_raises_after_last_attempt():
    queue = FlakyQueue(fail_times=99)
    with pytest.raises(ConnectionError):
        sts.set_transaction_status(queue, make_item(item_id=7), CONFIG)
    assert len(queue.calls) == 3


@pytest.mark.parametrize("kwargs, expected", [
    ({}, (7, QueueStatus.SUCCESS, None, False)),
    ({"business_exception": BusinessRuleException("bad cpf")}, (7, QueueStatus.FAILED, "bad cpf", True)),
    ({"system_exception": RuntimeError("timeout")}, (7, QueueStatus.FAILED, "RuntimeError: timeout", False)),
    # #7: an exception with no message still records what happened
    ({"system_exception": TimeoutError()}, (7, QueueStatus.FAILED, "TimeoutError", False)),
])
def test_arguments_sent_to_queue(kwargs, expected):
    queue = FlakyQueue()
    sts.set_transaction_status(queue, make_item(item_id=7), CONFIG, **kwargs)
    assert queue.calls == [expected]


def test_returns_the_status_the_queue_recorded():
    queue = FlakyQueue(result=QueueStatus.RETRIED)
    result = sts.set_transaction_status(queue, make_item(item_id=7), CONFIG,
                                        system_exception=RuntimeError("x"))
    assert result is QueueStatus.RETRIED


def test_defaults_when_config_keys_missing():
    queue = FlakyQueue(fail_times=1)
    sts.set_transaction_status(queue, make_item(item_id=7), {})
    assert len(queue.calls) == 2


@pytest.mark.parametrize("error, text", [
    (BusinessRuleException("Invalid CPF"), "Invalid CPF"),
    (BusinessRuleException(), "BusinessRuleException"),
    (TimeoutError(), "TimeoutError"),
    (KeyError("phone"), "KeyError: 'phone'"),
    (ValueError("   "), "ValueError"),
])
def test_describe_error(error, text):
    assert describe_error(error) == text
