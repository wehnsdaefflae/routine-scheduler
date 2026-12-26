"""One rung: a supervisor is started as a child of the run it judges, on its own pattern, role and
pinned budget, and its directive comes back as freight. Every way it can go has an event of its
own: dispatched and answered, answered without a directive, skipped, or broken. None of them can
end the run, and only a directive that says something reaches it."""

from __future__ import annotations

import ast
import json

import pytest

from ladder_fakes import LadderCtx, LadderLoop, LadderSub, LadderSubs, ladder_directive
from rsched.engine.loop.loop import EngineLoop
from rsched.engine.oversight import directive, ladder
from rsched.messages import inbox
from tree_index import SRC, Parsed, over

SETTINGS = {"enabled": True, "turn_interval": 15, "rung_height": 3, "oversight_turns": 12}


def _answering(**over) -> LadderSubs:
    """A supervisor that hands back a directive."""
    return LadderSubs(LadderSub(summary=json.dumps(ladder_directive(**over))))


def _escalate(ctx, subs, says=(), instruction="", reason="interval"):
    ladder.escalate(LadderLoop(ctx, subs, list(says), instruction), reason, SETTINGS)
    return ctx


def _delivered(tmp_path) -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((tmp_path / "inbox").glob("msg-*.json"))]


class _Exploding(LadderSubs):
    def start_child(self, action, *, mode, prefix, overrides=None):
        raise RuntimeError("the supervisor's thread could not start")


# --- how it is started ---------------------------------------------------------------------

def test_a_rung_runs_as_an_oversight_child_on_the_supervisor_role_with_a_pinned_budget(tmp_path):
    """A child's budget is a share of the parent's remainder by default, which would starve a
    supervisor late in a run (D164). Its pattern is its own and never the generic one: its output
    binds another run."""
    subs = _answering()
    _escalate(LadderCtx(tmp_path), subs)
    [call] = subs.calls
    assert call["mode"] == "oversight"
    assert call["overrides"] == {"turns": 12}
    assert call["action"]["model"] == "supervisor"
    assert call["action"]["workflow"] == ladder.SUPERVISOR_WORKFLOW == "supervise-a-run"


def test_the_brief_carries_the_goal_the_worker_s_words_and_what_may_be_answered(tmp_path):
    """The goal is verbatim: drift into a summary cannot be seen against that summary."""
    subs = _answering()
    _escalate(LadderCtx(tmp_path), subs, ["Reading the queue.", "Building item one."],
              "Ship the thing.")
    prompt = subs.calls[0]["action"]["prompt"]
    assert "Ship the thing." in prompt and "Building item one." in prompt
    for word in (*directive.VERDICTS, *directive.DISPOSITIONS):
        assert word in prompt


def test_the_brief_claims_only_the_evidence_it_has(tmp_path):
    """The worker was never asked the three questions, so they are the rung's to answer; its
    newest lines are the tail of the interval's own and no second source; and where its account
    and the counts disagree, the counts are the evidence (R3320)."""
    lines = ["one.", "two.", "three.", "four."]
    subs = _answering()
    _escalate(LadderCtx(tmp_path), subs, lines)
    prompt = subs.calls[0]["action"]["prompt"]
    evidence = json.loads(prompt.split("```json\n")[1].split("\n```")[0])
    assert evidence["worker_says"] == lines[-3:]
    assert len(evidence["worker_questions"]) == 3
    assert "YOURS to answer" in prompt and "own answers to" not in prompt
    assert "the counts are the evidence" in prompt


def test_the_rung_that_read_the_window_closes_it(tmp_path):
    """Whatever it then managed to say, or two rungs would judge the same turns. The event that
    fired it is spent, and the worker's own turn does not move."""
    ctx = LadderCtx(tmp_path, turn=40)
    ctx.escalation_requested = ctx.outcome_claimed_met = True
    _escalate(ctx, LadderSubs(LadderSub(summary="not a directive")), reason="worker_requested")
    assert (ctx.last_rung_turn, ctx.turn) == (40, 40)
    assert (ctx.escalation_requested, ctx.outcome_claimed_met) == (False, False)


# --- what comes back -----------------------------------------------------------------------

def test_a_redirect_reaches_the_worker_on_the_oversight_channel(tmp_path):
    """It speaks as the run's user would, and says that the user outranks it."""
    ctx = _escalate(LadderCtx(tmp_path), _answering())
    [record] = _delivered(tmp_path)
    assert record["via"] == "oversight"
    assert "Go back to the queue's first item." in record["text"]
    assert "A user message outranks it." in record["text"]
    assert ctx.transcript.kinds() == ["oversight_dispatch", "oversight_directive"]


def test_a_continue_verdict_is_recorded_and_injects_nothing(tmp_path):
    """A healthy run never learns that it is watched."""
    ctx = _escalate(LadderCtx(tmp_path), _answering(verdict="on_track", disposition="continue",
                                                    instruction=[]))
    assert _delivered(tmp_path) == []
    assert ctx.transcript.kinds() == ["oversight_dispatch", "oversight_directive"]


@pytest.mark.parametrize(("next_rung_in", "after"), [(10, 10), (999, 15), (None, 15)],
                         ids=["shorter", "longer", "unsaid"])
def test_a_supervisor_may_shorten_its_next_interval_and_never_lengthen_it(
        tmp_path, next_rung_in, after):
    """A huge one would be a rung switching itself off. Leaving it out loses nothing else."""
    answer = ladder_directive(next_rung_in=next_rung_in)
    if next_rung_in is None:
        del answer["next_rung_in"]
    ctx = _escalate(LadderCtx(tmp_path), LadderSubs(LadderSub(summary=json.dumps(answer))))
    assert ctx.next_rung_in == after
    assert len(_delivered(tmp_path)) == 1


# --- the ways it does not ------------------------------------------------------------------

@pytest.mark.parametrize("sub", [
    LadderSub(summary="Looks fine to me, carry on!"),
    LadderSub(summary='{"verdict": "nonsense", "disposition": "redirect"}'),
    LadderSub(status="failed", summary=json.dumps(ladder_directive())),
    LadderSub(summary=""),
], ids=["prose", "malformed", "the rung failed", "it said nothing"])
def test_a_rung_without_a_usable_directive_changes_nothing(tmp_path, sub):
    """It ran, and that is on record."""
    ctx = _escalate(LadderCtx(tmp_path), LadderSubs(sub))
    assert _delivered(tmp_path) == []
    assert ctx.transcript.kinds() == ["oversight_dispatch", "oversight_no_directive"]


def test_a_child_that_cannot_be_started_is_a_skip_with_its_reason(tmp_path):
    """The ordinary case on a deep or spent tree, and no error."""
    ctx = _escalate(LadderCtx(tmp_path), LadderSubs("child budget exhausted"))
    assert _delivered(tmp_path) == []
    assert ctx.transcript.kinds() == ["oversight_dispatch", "oversight_skipped"]
    assert ctx.transcript.events[-1][1]["reason"] == "child budget exhausted"


@pytest.mark.parametrize("home", ["without the pattern", "unconfigured"])
def test_without_the_supervisor_pattern_no_child_is_started(tmp_path, home):
    """An unknown pattern degrades to the generic recipe: an uninstructed run holding authority
    over this one. The window stays open, since nobody read it."""
    ctx = LadderCtx(tmp_path, turn=40, library=False)
    if home == "unconfigured":
        ctx.server.libraries_home = None
    ctx.last_rung_turn = 10
    subs = _answering()
    _escalate(ctx, subs)
    assert subs.calls == [] and _delivered(tmp_path) == []
    [(kind, payload)] = ctx.transcript.events
    assert kind == "oversight_skipped"
    assert (ladder.SUPERVISOR_WORKFLOW if home != "unconfigured" else "no library home") \
        in payload["reason"]
    assert ctx.last_rung_turn == 10


def test_a_rung_that_breaks_does_not_end_the_run_and_is_not_called_a_skip(tmp_path):
    """A ladder that always broke would otherwise read as one that always declined."""
    ctx = LadderCtx(tmp_path, turn=99, ladder={"enabled": True})
    ctx.root_run_dir = tmp_path
    ladder.at_boundary(LadderLoop(ctx, _Exploding(None)))
    assert ctx.transcript.kinds() == ["oversight_dispatch", "oversight_failed"]
    assert "could not start" in ctx.transcript.events[-1][1]["error"]


# --- against the real parts ----------------------------------------------------------------

@over(SRC / "engine" / "oversight")
def _loop_attributes(parsed: Parsed) -> set[str]:
    """The attributes a file of the ladder reads off `loop`."""
    return {node.attr for node in parsed.nodes
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
            and node.value.id == "loop"}


def test_the_ladder_reads_only_what_the_real_loop_has():
    """The loop in this file is a fake, and a name only the fake carries kills every rung in
    production while these tests pass (R2348)."""
    read = set().union(*_loop_attributes().values())
    assert {"children", "ctx"} <= read
    assert read <= set(EngineLoop.__annotations__) | set(dir(EngineLoop))


def test_the_supervisor_pattern_ships_with_the_library():
    """Without it the skip above would keep the feature dark on every instance."""
    seed = SRC.parents[1] / "library-seed" / "workflows"
    assert (seed / f"{ladder.SUPERVISOR_WORKFLOW}.py").is_file()


def test_the_inbox_takes_a_directive(tmp_path):
    """The one writer refuses a channel it does not know."""
    inbox.file_message(tmp_path, "Go back.", via="oversight", source="rung-1")
    assert _delivered(tmp_path)[0]["via"] == "oversight"
