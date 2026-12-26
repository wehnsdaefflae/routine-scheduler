"""What a run is told about its budgets: what is LEFT rides every observation as a fact, and each
warning line is an event said once."""

from __future__ import annotations

import pytest

from helpers import run_context, server_config
from rsched.core.paths import read_json
from rsched.engine.budgets import turnwindow
from rsched.engine.budgets.turnwindow import budget_left, status_budgets
from scripted_endpoint import finish, write_file
from scripted_run import TS, run_scripted


def _line(*, wall: int = 45, ceiling: int = -1, tokens: int | None = None, **block) -> str:
    """The line rendered from a status.json budget block, 13 turns into 60 unless overridden."""
    args = {"turn": 13, "base_turn": 0, "max_turns": 60, "max_total_turns": 180,
            "turns_left": 47, "wall_left_min": 38.5, "spent": None, **block}
    return budget_left(status_budgets(**args), wall_ceiling_min=wall, token_ceiling=ceiling,
                       tokens_left=tokens)


@pytest.mark.parametrize(("given", "line"), [
    pytest.param({"ceiling": 500_000, "tokens": 412_345},
                 "\n[BUDGET LEFT: 47 of 60 turns · 38 of 45 min · 412,345 of 500,000 tokens]",
                 id="every-axis-limited"),
    pytest.param({}, "\n[BUDGET LEFT: 47 of 60 turns · 38 of 45 min]", id="unlimited-tokens"),
    pytest.param({"wall_left_min": None}, "\n[BUDGET LEFT: 47 of 60 turns]",
                 id="unlimited-time"),
    pytest.param({"turns_left": None}, "\n[BUDGET LEFT: 38 of 45 min]", id="unlimited-turns"),
    pytest.param({"turns_left": None, "wall_left_min": None}, "", id="no-ceiling-at-all"),
    pytest.param({"turn": 348, "base_turn": 327, "max_turns": 200, "turns_left": 179},
                 "\n[BUDGET LEFT: 179 of 200 turns (this resume window, re-based at turn 327)"
                 " · 38 of 45 min]", id="resumed-window"),
])
def test_the_line_is_each_remainder_beside_its_ceiling_and_nothing_else(given, line):
    """Exactly these bytes: they are paid on every turn, so an unlimited axis costs none, there
    is no word of advice, and a resumed run reads its window's remainder rather than its
    cumulative turn count."""
    assert _line(**given) == line


def test_the_tail_is_the_same_reading_status_json_records(make_routine, tmp_path):
    d = make_routine(slug="oneread", budgets={"max_turns": 60, "max_wall_clock_min": 45})
    ctx = run_context(d, TS, server=server_config(libraries_home=tmp_path / "libraries"))
    ctx.turn = 13
    block = turnwindow.budget_block(ctx)
    assert block["turns_left"] == 47 and block["window_turns"] == 13
    tail = turnwindow.budget_tail(ctx)
    assert f"{block['turns_left']} of 60 turns" in tail
    assert f"{block['wall_clock_left_s'] // 60} of 45 min" in tail
    ctx.write_status()
    recorded = read_json(ctx.run_dir / "status.json")["budgets"]
    assert recorded["turns_left"] == block["turns_left"]
    assert recorded["max_turns"] == 60 and recorded["base_turn"] == 0


@pytest.mark.parametrize(("ceiling", "shows_tokens"), [(100_000, True), (-1, False)])
def test_every_observation_tells_the_run_what_is_left(make_routine, scripted, ceiling,
                                                      shows_tokens):
    """The line rides every observation and MOVES: a number composed into the prompt once would
    be frozen at turn 1."""
    _d, ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        *[write_file(f"state/p{i}.txt", say=f"Step {i}.") for i in range(4)], finish(),
    ], budgets={"max_turns": 12, "max_wall_clock_min": 45, "max_total_tokens": ceiling})
    assert status == "ok"
    tails = [m["content"].split("[BUDGET LEFT: ")[1] for m in ep.calls[-1]["messages"]
             if m["role"] == "user" and "[BUDGET LEFT:" in m["content"]]
    assert [t.split(" turns")[0] for t in tails] == ["11 of 12", "10 of 12", "9 of 12",
                                                     "8 of 12"]
    assert all(" of 45 min" in t for t in tails)
    assert all((" of 100,000 tokens" in t) is shows_tokens for t in tails)
    if shows_tokens:       # the live meter, not a restated ceiling
        left = [int(t.split(" of 100,000")[0].split("· ")[-1].replace(",", "")) for t in tails]
        assert left == sorted(left, reverse=True) and left[-1] < left[0] < 100_000


def test_each_warning_line_is_said_once_at_the_turn_that_crosses_it(make_routine, scripted):
    """85% and 95% of a 20-turn budget are turns 17 and 19: two events on the record, never a
    countdown repeated on every turn above a line, which reads as a pace to wrap up to."""
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        *[write_file(f"state/p{i}.txt", say=f"Step {i}.") for i in range(19)], finish(),
    ], budgets={"max_turns": 20})
    assert status == "ok"
    warned = {e["turn"]: e["payload"]["tails"] for e in events if e["type"] == "observation"
              and "converge DELIBERATELY" in e["payload"].get("tails", "")}
    assert list(warned) == [17, 19]
    assert "~3 turns left" in warned[17] and "~1 turns left" in warned[19]
    shown = [m for m in ep.calls[-1]["messages"]
             if m["role"] == "user" and "converge DELIBERATELY" in m["content"]]
    assert len(shown) == 2
