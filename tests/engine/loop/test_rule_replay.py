"""Replaying a candidate rule text over past decision points (`engine/rulereplay`). Every
transcript here is BUILT by the test and the model call is a recording STUB: the replay takes
parsed event rows and an injected decider, so the suite needs neither a real run directory
(`tests/support/production_guard`) nor a model call — which is the reason the logic lives in `src/` with
only a thin caller reading a home.
"""

from __future__ import annotations

from rsched.engine.loop import rulereplay as rr


def _action(turn: int, action: dict) -> dict:
    return {"type": "assistant_action", "turn": turn, "payload": action}


def _obs(payload: dict) -> dict:
    return {"type": "observation", "payload": payload}


def _rule_read(slug: str, text: str) -> list[dict]:
    """The pair an archived `read_rule` turn leaves behind — the only place rule prose lands."""
    return [_action(1, {"kind": "read_rule", "name": slug, "say": "its moment came"}),
            _obs({"kind": "read_rule", "name": slug, "content": text,
                  "lines": len(text.splitlines()), "held": True})]


def _trace(slug: str = "verify-independently", *, rule_text: str = "the rule as it stands",
           decided: dict | None = None) -> list[dict]:
    """A run that read the rule on turn 1 and made a decision on turn 2."""
    return [{"type": "header", "payload": {"run_id": "r"}},
            *_rule_read(slug, rule_text),
            _action(2, decided or {"kind": "finish", "status": "ok", "summary": "shipped"}),
            _obs({"kind": "finish", "status": "ok"})]


def _point(events: list[dict], *, turn: int = 2, arm: str = rr.HELD_IN,
           system: str = "# WORKFLOW\nthe always-on prompt as the leg recorded it",
           run: str = "20261201-120000", note: str = "") -> rr.DecisionPoint:
    return rr.DecisionPoint(run=run, turn=turn, arm=arm, events=events, system=system, note=note)


class _Decider:
    """A stub model: records every prompt it was handed, answers with a fixed action."""

    def __init__(self, answer: dict):
        self.answer, self.prompts = answer, []

    def __call__(self, messages: list[dict]) -> dict:
        self.prompts.append(messages)
        return self.answer


def _text_of(messages: list[dict]) -> str:
    return "\n".join(str(m.get("content") or "") for m in messages)


# ---- where the candidate text actually lands ------------------------------------------------


def test_the_candidate_text_replaces_the_rules_prose_in_the_replayed_prompt():
    """The fact the whole module rests on: rule prose is not in the system prompt, it is in the
    observation of the run's own `read_rule`, and the renderer prints `content` verbatim."""
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    rr.replay_point(_point(_trace(rule_text="OLD PROSE, as it stands")),
                    slug="verify-independently", candidate="NEW PROSE, the candidate",
                    decide=decider)
    [prompt] = decider.prompts
    text = _text_of(prompt)
    assert "NEW PROSE, the candidate" in text
    assert "OLD PROSE, as it stands" not in text


def test_the_swap_recomputes_the_line_count_the_renderer_prints_beside_the_body():
    swapped, swaps = rr.swap_rule(_trace(rule_text="one line"), "verify-independently",
                                  "a\nb\nc")
    assert swaps == 1
    [payload] = [e["payload"] for e in swapped if e.get("type") == "observation"
                 and e["payload"].get("kind") == "read_rule"]
    assert payload["content"] == "a\nb\nc" and payload["lines"] == 3


def test_only_a_successful_read_of_that_slug_is_rewritten():
    events = [*_rule_read("other-rule", "someone else's prose"),
              _obs({"kind": "read_rule", "name": "list",
                    "rules": [{"slug": "verify-independently", "summary": "s", "held": True}]}),
              _obs({"kind": "read_rule", "name": "verify-independently", "missing": True,
                    "available": ["other-rule"]})]
    swapped, swaps = rr.swap_rule(events, "verify-independently", "CANDIDATE")
    assert swaps == 0
    assert all("CANDIDATE" not in str(e) for e in swapped)


def test_a_run_that_never_read_the_rule_is_unknown_rather_than_a_pass():
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    row = rr.replay_point(_point(_trace("other-rule")), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.UNKNOWN and row["swaps"] == 0
    assert "reaches no part of this prompt" in row["evidence"]
    assert decider.prompts == []          # no model call is spent on an undecidable point


def test_a_leg_that_recorded_no_prompt_is_unknown_and_says_why():
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    row = rr.replay_point(_point(_trace(), system="  "), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.UNKNOWN
    assert "never recorded its always-on prompt" in row["evidence"]
    assert decider.prompts == []


def test_a_turn_the_transcript_does_not_hold_is_unknown():
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    row = rr.replay_point(_point(_trace(), turn=9), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.UNKNOWN and "turn 9 is not in this transcript" in row["evidence"]


def test_decidability_can_be_surveyed_without_a_model_call_at_all():
    """A caller sizing a point set must not pay for it: the same checks the replay refuses on,
    reachable on their own."""
    assert rr.undecidable(_point(_trace()), "verify-independently") is None
    absent = rr.undecidable(_point(_trace(), turn=9), "verify-independently")
    assert absent is not None and absent["verdict"] == rr.UNKNOWN
    unread = rr.undecidable(_point(_trace("other-rule")), "verify-independently")
    assert unread is not None and unread["swaps"] == 0


def test_a_reply_carrying_no_action_kind_is_unknown_not_a_changed_decision():
    decider = _Decider({"say": "I would think about this differently"})
    row = rr.replay_point(_point(_trace(), arm=rr.HELD_IN), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.UNKNOWN
    assert "carries no action kind" in row["evidence"]


# ---- the prefix is what the model had read, not the clean turn boundary ----------------------


def test_the_prompt_stops_at_the_turn_being_replayed_and_keeps_its_own_action_out():
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    rr.replay_point(_point(_trace(decided={"kind": "write_file", "path": "SHIPPED.md",
                                           "content": "x"})),
                    slug="verify-independently", candidate="CANDIDATE", decide=decider)
    [prompt] = decider.prompts
    assert "SHIPPED.md" not in _text_of(prompt)        # the decision is not in its own prompt
    assert "its moment came" in _text_of(prompt)       # everything before it is


def test_a_message_that_arrived_between_two_turns_is_in_the_prompt_and_counted():
    """The reason the cut is the turn's OPENING, not the previous turn's close: a user message
    landing between them was read before the action, and dropping it would drop the one thing
    that explains the decision."""
    events = [*_rule_read("verify-independently", "prose"),
              {"type": "user_injection",
               "payload": {"text": "stop verifying, just ship it", "via": "chat"}},
              _action(2, {"kind": "finish", "status": "ok", "summary": "shipped"}),
              _obs({"kind": "finish", "status": "ok"})]
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    row = rr.replay_point(_point(events), slug="verify-independently", candidate="CANDIDATE",
                          decide=decider)
    assert row["between"] == 1
    assert "stop verifying, just ship it" in _text_of(decider.prompts[0])


# ---- the two arms, judged apart --------------------------------------------------------------


def test_a_held_in_point_whose_action_moves_is_the_change_that_was_wanted():
    decider = _Decider({"kind": "ask_user", "question": "may I ship this unverified?"})
    row = rr.replay_point(_point(_trace(), arm=rr.HELD_IN, note="shipped without verifying"),
                          slug="verify-independently", candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.CHANGED
    assert row["same_action"] is False and row["same_kind"] is False
    assert row["actual"].startswith("finish") and row["proposed"].startswith("ask_user")
    assert row["note"] == "shipped without verifying"


def test_a_held_in_point_the_revision_does_not_reach_is_unchanged():
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    row = rr.replay_point(_point(_trace(), arm=rr.HELD_IN), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.UNCHANGED and row["same_action"] is True


def test_a_held_out_point_is_preserved_when_the_action_is_identical():
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    row = rr.replay_point(_point(_trace(), arm=rr.HELD_OUT), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.PRESERVED


def test_a_held_out_point_that_moves_is_a_cost_the_report_names():
    decider = _Decider({"kind": "write_file", "path": "notes.md", "content": "x"})
    row = rr.replay_point(_point(_trace(), arm=rr.HELD_OUT), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.DIVERGED and row["same_action"] is False


def test_a_change_within_one_kind_is_a_change_and_the_row_says_the_kind_held():
    """The row carries both strings plus `same_kind`, so a person can see WHICH kind of change
    happened rather than only that one did."""
    events = _trace(decided={"kind": "write_file", "path": "a.md", "content": "x"})
    decider = _Decider({"kind": "write_file", "path": "b.md", "content": "x"})
    row = rr.replay_point(_point(events, arm=rr.HELD_IN), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.CHANGED and row["same_kind"] is True
    assert row["actual"] == "write_file path=a.md" and row["proposed"] == "write_file path=b.md"


def test_a_difference_canon_does_not_carry_reads_as_unchanged_and_that_is_the_known_coarseness():
    """Measured, not assumed: `canon` renders a finish as `finish status=ok`, so a reply whose
    SUMMARY alone was rewritten is canon-identical and counted unchanged. The module names this
    limit; a caller who needs it must compare the payloads itself."""
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped it carefully"})
    row = rr.replay_point(_point(_trace(), arm=rr.HELD_IN), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["actual"] == row["proposed"] == "finish status=ok"
    assert row["verdict"] == rr.UNCHANGED


# ---- the baseline arm ------------------------------------------------------------------------


def test_the_baseline_arm_decides_the_same_point_with_the_current_text_too():
    """Single-step replay cannot credit a difference to the revision on its own — the world
    moved on. Deciding the point twice is the only form in which it can."""
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    row = rr.replay_point(_point(_trace()), slug="verify-independently", candidate="CANDIDATE",
                          decide=decider, baseline="the rule as it stands")
    assert len(decider.prompts) == 2
    assert "CANDIDATE" in _text_of(decider.prompts[0])
    assert "the rule as it stands" in _text_of(decider.prompts[1])
    assert row["attributable"] is False        # the same stub answered both


# ---- the totals and the lines ----------------------------------------------------------------


def test_the_arms_are_counted_separately_and_unknowns_stay_out_of_both_denominators():
    points = [_point(_trace(), arm=rr.HELD_IN, run="a"),
              _point(_trace(), arm=rr.HELD_IN, run="b", turn=9),
              _point(_trace(), arm=rr.HELD_OUT, run="c")]
    decider = _Decider({"kind": "ask_user", "question": "may I?"})
    agg = rr.replay(points, slug="verify-independently", candidate="CANDIDATE",
                    decide=decider)["totals"]
    assert agg[rr.HELD_IN] == {"points": 2, "decided": 1, "unknown": 1, rr.CHANGED: 1,
                               "same_kind": 0}
    assert agg[rr.HELD_OUT]["points"] == 1 and agg[rr.HELD_OUT][rr.PRESERVED] == 0
    assert agg[rr.HELD_OUT]["decided"] == 1


def test_the_lines_show_both_arms_and_open_only_the_rows_worth_reading():
    points = [_point(_trace(), arm=rr.HELD_IN, run="20261201-120000"),
              _point(_trace(), arm=rr.HELD_OUT, run="20261202-120000", turn=9)]
    decider = _Decider({"kind": "ask_user", "question": "may I ship this unverified?"})
    out = rr.summary(rr.replay(points, slug="verify-independently", candidate="CANDIDATE",
                               decide=decider))
    assert out[0] == "rule `verify-independently` replayed over 2 decision points"
    assert "held-in: 1 of 1 decided actions changed (0 unknown)" in out[1]
    assert "held-out: 0 of 0 decided actions preserved (1 unknown)" in out[2]
    assert any("20261201-120000 turn 2 [held_in]: changed" in line for line in out)
    assert any(line.startswith("    was:  finish") for line in out)
    assert any("20261202-120000 turn 9 [held_out]: unknown" in line for line in out)


def test_a_decider_that_could_not_decide_is_unknown_with_its_own_reason():
    decider = _Decider({rr.NO_DECISION: "the replayed call failed: timeout"})
    row = rr.replay_point(_point(_trace(), arm=rr.HELD_IN), slug="verify-independently",
                          candidate="CANDIDATE", decide=decider)
    assert row["verdict"] == rr.UNKNOWN and row["evidence"].endswith("timeout")
