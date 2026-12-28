"""Work with a time limit: the caller is never held longer, and never given half a result as a whole
one."""

import threading
import time

import pytest

from rsched.core.bounded import within_seconds


def test_the_caller_goes_on_when_the_work_does_not_answer():
    release = threading.Event()
    began = time.monotonic()
    assert within_seconds(0.1, lambda _expired: release.wait(20)) is None
    release.set()
    assert time.monotonic() - began < 10


def test_a_loop_that_stopped_at_the_limit_does_not_pass_for_a_finished_one():
    def count(expired):
        n = 0
        while not expired():
            n += 1
        return n

    assert within_seconds(0.05, count) is None


def test_a_result_and_an_error_reach_the_caller():
    assert within_seconds(10, lambda expired: ("done", expired())) == ("done", False)
    with pytest.raises(PermissionError):
        within_seconds(10, lambda _expired: (_ for _ in ()).throw(PermissionError("no")))
