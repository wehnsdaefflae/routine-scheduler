"""A chain exhaustion records WHICH members were unusable, so one that was all down is told from one
abandoned past a member whose cooldown had lapsed. Asking what the chain looks like changes
nothing the next pick or failover sees."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from ctx_builders import make_ctx
from rsched.config import ModelRef
from rsched.endpoints import failover
from rsched.engine.models import fallback


@pytest.fixture(autouse=True)
def _clean_cooldowns():
    failover.reset()
    yield
    failover.reset()


def _ref(name: str, *, endpoint: str = "ep", model: str | None = None) -> tuple:
    return object(), ModelRef(endpoint=endpoint, model=model or f"id-{name}", name=name)


def test_every_member_is_reported_with_its_cooldown_remaining():
    """A member that never failed has no time left to wait, rather than a null."""
    chain = [_ref("a"), _ref("b"), _ref("c")]
    failover.mark_failed("ep", "id-b", cooldown_s=120.0)
    state = failover.chain_state(chain)
    assert [m["name"] for m in state] == ["a", "b", "c"], state
    assert [m["cooling"] for m in state] == [False, True, False], state
    assert 0 < state[1]["cooldown_left_s"] <= 120.0, state
    # a member with no mark carries no remaining time at all, never a negative or a null
    assert state[0]["cooldown_left_s"] == 0.0 and state[2]["cooldown_left_s"] == 0.0


def test_a_lapsed_cooldown_reads_as_usable():
    """The difference this record exists to show."""
    chain = [_ref("head"), _ref("fallback")]
    failover.mark_failed("ep", "id-head", cooldown_s=0.01)
    assert failover.chain_state(chain)[0]["cooling"] is True
    time.sleep(0.03)
    state = failover.chain_state(chain)
    assert state[0]["cooling"] is False, "an expired mark must read as usable"
    assert state[0]["cooldown_left_s"] == 0.0, state


def test_reading_the_state_changes_nothing_the_failover_will_see():
    """`pick` and `next_after` decide on the same registry, so a reader that cleared an expired mark
    would make an exhaustion's own record part of the chain's behaviour."""
    chain = [_ref("a"), _ref("b")]
    failover.mark_failed("ep", "id-a", cooldown_s=0.01)
    time.sleep(0.03)
    before = failover.pick(chain)
    failover.chain_state(chain)
    failover.chain_state(chain)
    assert failover.pick(chain) is before, "reading the state moved the chain"


def test_the_exhaustion_event_carries_the_members_and_the_usable_count(tmp_path):
    """`not_cooling` leaves out the member that just failed: it is cooling by construction, so
    counting it would report every exhaustion as having had a usable member left."""
    chain = [_ref("head"), _ref("mid"), _ref("tail")]
    failover.mark_failed("ep", "id-mid", cooldown_s=300.0)
    failover.mark_failed("ep", "id-tail", cooldown_s=0.01)
    time.sleep(0.03)                                  # tail's mark lapses; mid's does not
    home = tmp_path / "routines"
    (home / ".control").mkdir(parents=True)
    loop = SimpleNamespace(ctx=make_ctx(home, slug="probe", run_ts="20260717-080000"))
    fallback._log_chain_exhausted(loop, chain, chain[0][1],
                                 Exception("provider rejected the request"))
    rows = [json.loads(line) for line
            in (home / ".control" / "health-events.jsonl").read_text().splitlines() if line]
    row = next(r for r in rows if r["event"] == "model_chain_exhausted")
    assert [m["name"] for m in row["chain_members"]] == ["head", "mid", "tail"], row
    assert row["chain_members"][1]["cooling"] is True
    assert row["chain_members"][2]["cooling"] is False
    # head failed at this seam and is excluded; mid is cooling; only tail counts as usable
    assert row["not_cooling"] == 1, row
    # and the row names WHOSE chain it was — a sweep groups on it (F1063 found nothing pinned it)
    assert (row["routine"], row["run_id"]) == ("probe", "probe:20260717-080000"), row
