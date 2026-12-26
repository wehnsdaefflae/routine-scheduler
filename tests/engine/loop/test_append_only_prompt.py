"""The composed prompt is a caching contract: from one turn to the next it is appended to and never
rewritten, so a provider's cached prefix stays valid. The licensed exceptions are the cleanup of a
schema retry and an erasing rule unbind, held here, and compaction and the media fallback, held
where those layers are tested."""

from __future__ import annotations

from itertools import pairwise

import pytest

from rsched.core.paths import atomic_write_json
from rsched.engine.loop.runtime import run_routine
from rsched.messages.inbox import file_message
from scripted_endpoint import finish, spawn, util, wait_, write_file
from scripted_run import PARENT, TS, probe, run_scripted, scripted_server


def _parents_prompts(ep) -> list[list[dict]]:
    """The message list of each completion the top-level run asked for, in order."""
    return [c["messages"] for c in ep.calls if PARENT in str(c["messages"][0]["content"])]


def _assert_each_extends_the_last(prompts: list[list[dict]]) -> None:
    for turn, (before, after) in enumerate(pairwise(prompts), start=1):
        assert after[:len(before)] == before, f"the prompt of turn {turn} was rewritten after it"
        assert len(after) > len(before)


def test_every_turn_only_appends_to_the_prompt_before_it(make_routine, scripted):
    """Over everything a turn boundary may add: observations with their tails, a failed call, a
    repeat warning, a user message, a child's start and end, a deferred finish, budget lines."""
    d = make_routine(slug="appender", budgets={"max_turns": 11})

    def acts_as_a_message_lands():
        file_message(d, "also mention the moon", via="web")
        return probe("Working.")

    same = util("nonexistent-util", say="Trying it.")
    ep = scripted([
        (PARENT, finish()),                       # set aside: nothing was done yet
        (PARENT, acts_as_a_message_lands),
        *[(PARENT, dict(same)) for _ in range(3)],
        (PARENT, spawn("CHILD-A: a small job.", label="a")),
        ("CHILD-A", finish(summary="child done")),
        (PARENT, wait_(all_=True)),
        *[(PARENT, write_file(f"state/p{i}.txt", say=f"Step {i}.")) for i in range(3)],
        (PARENT, finish()),
    ])
    status, _run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    assert status == "ok"
    prompts = _parents_prompts(ep)
    assert len(prompts) == 11
    _assert_each_extends_the_last(prompts)
    shown = "".join(str(m["content"]) for m in prompts[-1])
    for added in ("finish REJECTED", "also mention the moon", "ENGINE WARNING", "child done",
                  "converge DELIBERATELY"):
        assert added in shown, f"the run was meant to exercise {added!r}"


def test_a_schema_retry_leaves_the_prompt_as_the_turn_found_it(make_routine, scripted):
    """While the turn is being asked for, its rejected replies come after everything the turn
    began with; its accepted action replaces them, and what came before is still unchanged."""
    _d, ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        probe(), "no JSON at all", "still none", probe("More work."), finish()])
    assert status == "ok"
    first, asked, retried, retried_again, after = _parents_prompts(ep)
    _assert_each_extends_the_last([first, asked])
    for later in (retried, retried_again, after):
        assert later[:len(asked)] == asked
    assert "still none" in str(retried_again) and "no JSON at all" in str(retried)
    assert "still none" not in str(after) and "no JSON at all" not in str(after)


@pytest.mark.parametrize("erase", [False, True], ids=["unbound", "unbound-and-erased"])
def test_only_an_erasing_unbind_rewrites_and_only_what_carried_the_rule(make_routine, scripted,
                                                                        erase):
    """An unbind tells the run the rule no longer binds and leaves the prompt as it was. Erasing
    withdraws the prose as well: the one message that carried it becomes a tombstone in place."""
    d = make_routine(slug="unbinder")
    server = scripted_server(d)
    server.rules_home.mkdir(parents=True, exist_ok=True)
    (server.rules_home / "house-style.md").write_text(
        "---\ndescription: d\n---\nWrite in the plain style.\n", encoding="utf-8")

    def signals(**signal):
        def act():
            atomic_write_json(d / "runs" / TS / "control.json", signal)
            return probe()
        return act

    ep = scripted([signals(add_rules={"slugs": ["house-style"], "ts": "t1"}), probe("More."),
                   signals(drop_rules={"slugs": ["house-style"], "erase": erase, "ts": "t2"}),
                   finish()])
    status, _run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    *_, held, after = _parents_prompts(ep)
    [carrier] = [i for i, m in enumerate(held) if "Write in the plain style." in str(m["content"])]
    rewritten = [i for i, m in enumerate(held) if after[i] != m]
    assert rewritten == ([carrier] if erase else [])
    assert ("Write in the plain style." in str(after)) is not erase
    assert "UNBOUND the general rule(s) 'house-style'" in str(after)
