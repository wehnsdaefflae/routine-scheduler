"""An action the engine performed for a rule is by-rule work and no part of a run's own measures:
no turn went to it, and its failing is not the run's friction."""

from __future__ import annotations

import pytest

from rsched.measures import frictions, overhead
from rsched.measures.overhead_reading import BY_RULE
from rsched.runs.transcript import PERFORMED

ROOT = "/r/x"
MARK = {PERFORMED: {"by": "r/a", "point": "turn-boundary", "action": "script:check", "line": "l"}}
OWN = [{"type": "assistant_action", "turn": 1, "payload": {"kind": "read_rule", "name": "x"}},
       {"type": "observation", "turn": 1, "payload": {"kind": "read_rule", "name": "x"}},
       {"type": "assistant_action", "turn": 2, "payload": {"kind": "util", "name": "fetch"}},
       {"type": "observation", "turn": 2, "payload": {"kind": "util", "name": "fetch", "exit": 0}}]

RESULTS = [{"kind": "script", "name": "check", "exit": 0},
           {"kind": "script", "name": "check", "exit": 1},
           {"kind": "read_rule", "name": "x"},
           {"kind": PERFORMED, "error": "not permitted"}]


@pytest.mark.parametrize("result", RESULTS)
def test_it_is_by_rule_whatever_it_was_and_however_it_ended(result):
    action = {"kind": "read_rule", "name": "x"}
    assert overhead.classify(action, {**result, **MARK}, ROOT) == BY_RULE


@pytest.mark.parametrize("result", RESULTS)
def test_it_moves_neither_the_share_nor_the_frictions_of_the_run(result):
    """The bar is calibrated on what runs did, so a rule may not dilute a share either."""
    performed = {"type": "observation", "payload": {**result, **MARK}}
    mixed = [*OWN[:2], performed, *OWN[2:], performed]
    assert overhead.from_events(mixed, ROOT) == overhead.from_events(OWN, ROOT)
    assert frictions.from_events(mixed, ()) == frictions.from_events(OWN, ()) == {}
