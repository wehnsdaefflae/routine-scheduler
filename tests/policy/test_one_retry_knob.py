"""Two backoff schedules run over ONE knob, `RSCHED_RETRY_BASE_DELAY`, and one function reads it: a second
read is how a schedule stops being zeroed in the suite and spends the gate's time on real sleeps."""

from __future__ import annotations

from tree_index import SRC, Parsed, over


@over(SRC)
def _names_the_knob(file: Parsed) -> bool:
    return "RSCHED_RETRY_BASE_DELAY" in file.text


def test_only_the_transport_reads_the_retry_unit():
    readers = [p.relative_to(SRC).as_posix() for p, found in _names_the_knob().items() if found]
    assert readers == ["endpoints/transport.py"], "call `transport.retry_base_delay()`"
