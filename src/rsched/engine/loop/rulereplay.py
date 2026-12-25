"""Replaying a candidate LIBRARY RULE TEXT over past DECISION POINTS — what each run would
have done had the revision been in force, measured before it reaches anybody.

A rule revision is deployed to every routine that holds it at once, and the only evidence it
was an improvement arrives afterwards, one live run at a time. The archive already holds the
prompts: a stored transcript replays into the exact message list the model read
(`history.replay_messages`, byte-identical because it uses the same renderers the live path
used), so the same decision can be put again with one word of the prompt changed. That makes
the revision testable — ask the model to choose again at the turns the revision is ABOUT, and
at turns it should leave alone, and read the two answers separately.

The two arms are the whole method, and a one-armed result is not evidence:

- a HELD-IN point is a turn where the failure the revision targets actually happened. The
  action SHOULD change. Every change is counted, never only the changes into the shape the
  author hoped for — a revision that moves the action somewhere worse has still moved it.
- a HELD-OUT point is an ok decision, preferably from a different holder of the same rule.
  The action should NOT get worse. Its measure is how much stays identical: a revision that
  fixes its target by perturbing every other decision is a cost, not a fix.

Where the candidate text actually lands, which is the fact this module is built on: rule prose
is NOT part of the composed system prompt (`composer.system_sections` inlines none of it). A
rule reaches a run only through the observation of its own `read_rule` action, and that
observation's renderer interpolates `content` verbatim (`observations.library`). So the swap is
made in the archived EVENT rows before the replay, and the engine's own renderer puts the
candidate text where the real text stood. A run that never read the rule before the turn being
replayed is therefore `unknown`, not a pass: the candidate reached no byte of that prompt.

The layer boundary, as the sibling offline replay (`engine/gatereplay`) draws it:

- this module is PURE. Input is parsed event rows plus the leg's recorded always-on prompt
  text; the model call is an INJECTED callable. It opens nothing and reaches no model, so it is
  importable from the suite, which may not read the live instance's homes
  (`tests/production_guard`) and may not spend a model call.
- the prompt is REPLAYED, never re-composed. The always-on sections are read back from what
  the leg recorded at boot (`engine/promptcapture`); re-composing one at read time would drain
  shared stores and write transcript events, and would not be the text that was sent anyway.
  A leg that recorded nothing is `unknown` for that reason, stated.

Three limits ride every result and belong in what the operator is shown:

- SINGLE-STEP. One action is re-decided against a frozen prefix. A revision whose effect is to
  make the NEXT three turns unnecessary cannot show that here.
- THE WORLD MOVED ON. The serving model, the harness contract and the library around the rule
  have all changed since the trace, so a difference is not attributable to the revision on its
  own. That is what the optional BASELINE arm is for: re-decide the same point with the rule's
  CURRENT text and compare the two answers, so what is reported is the revision's effect rather
  than the drift of everything else.
- JUDGING ACTIONS IS FUZZY, and this comparison errs in a known direction. It is mechanical:
  the engine's own canonical action string (`actionschema.canon`), plus the coarser "same
  kind". `canon` carries each kind's ONE identifying field, so a difference outside that field
  is invisible here — a reply whose summary alone was rewritten renders `finish status=ok`
  either way and is counted UNCHANGED. The comparison therefore UNDER-reports change rather
  than over-reporting it, and a caller who needs prose-level differences must compare the
  payloads itself. The counts orient; every row carries both action strings so a person reads
  the ones that matter.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from rsched.engine.actions.actionschema import canon
from rsched.runs import rewind

from . import history

#: Which arm a decision point belongs to — the distinction the whole method rests on.
HELD_IN = "held_in"
HELD_OUT = "held_out"

#: A point's verdict. `unknown` is a first-class answer and refutes nothing: it is what the
#: archive cannot settle (the turn is absent, the leg's prompt was never recorded, the run never
#: read the rule), the one rule the engine's sensors share (`engine/exitchecks`).
CHANGED = "changed"            # held-in: the action moved, which is what was wanted
UNCHANGED = "unchanged"        # held-in: the revision did not reach the failure
PRESERVED = "preserved"        # held-out: the action is identical, which is what was wanted
DIVERGED = "diverged"          # held-out: a decision the revision was not meant to touch moved
UNKNOWN = "unknown"
#: The key a decider answers with when it could not decide at all (its call failed): the
#: point is `unknown` with that text as its evidence.
NO_DECISION = "no_decision"

#: What the injected model call is: the replayed message list in, one action object out. The
#: caller owns the model, the schema and the retries; this module owns only the comparison.
Decide = Callable[[list[dict]], dict]


@dataclass(frozen=True)
class DecisionPoint:
    """One archived turn to re-decide, with everything the replay needs and nothing it does not.

    `events` are the parsed rows of that run's transcript (`engine/transcript.read_events`) and
    `system` the always-on prompt text of the leg that produced the turn, in prompt order
    (`engine/promptcapture.read`). Both are passed IN, because reading them means reading the
    live instance's homes and this module may not.
    """

    run: str
    turn: int
    arm: str
    events: list[dict] = field(default_factory=list)
    system: str = ""
    note: str = ""          # why this point is in the set: the failure it is evidence of


def opening_index(events: list[dict], turn: int) -> int | None:
    """The index of the FIRST `assistant_action` stamped with `turn` — where that turn began.

    A CHAINED turn carries one event per action, all stamped with the same turn, so the FIRST
    of them is the moment the model chose; the later ones were written in the same breath.
    """
    for i, ev in enumerate(events):
        if ev.get("type") == "assistant_action" and ev.get("turn") == turn:
            return i
    return None


def prefix(events: list[dict], turn: int) -> list[dict] | None:
    """The events the model had read when it chose `turn` — None when the turn is not stored.

    The boundary is the turn's own opening rather than the previous turn's close
    (`rewind.cut_index_for_turn`), and the difference is load-bearing: a user message, an
    injected report or a child's exit announcement arriving BETWEEN two turns sits after that
    close and was read before the action. Cutting at the clean turn boundary would drop exactly
    the message that explains the decision. `between` reports when the two disagree.
    """
    opening = opening_index(events, turn)
    return None if opening is None else events[:opening]


def between(events: list[dict], turn: int) -> int:
    """How many events arrived between the previous turn's close and this turn's opening.

    Usually zero. A non-zero count means the prompt carries messages the turn boundary itself
    does not account for, and is worth seeing in the row: those messages, not the rule, may be
    what the replayed decision is answering.
    """
    opening = opening_index(events, turn)
    cut = rewind.cut_index_for_turn(events, turn - 1)
    return 0 if opening is None or cut is None else max(0, opening - (cut + 1))


def swap_rule(events: list[dict], slug: str, text: str) -> tuple[list[dict], int]:
    """Put `text` where this rule's prose stood, and say how many observations it replaced.

    Only a successful read of THAT slug is rewritten: a `read_rule list` observation carries
    summaries rather than prose, and a miss carries none. `lines` is recomputed, because the
    renderer prints it beside the body and a stale count would be the one visible seam.
    """
    out: list[dict] = []
    swaps = 0
    for ev in events:
        payload = ev.get("payload")
        if (ev.get("type") == "observation" and isinstance(payload, dict)
                and payload.get("kind") == "read_rule" and payload.get("name") == slug
                and payload.get("content") is not None):
            out.append(ev | {"payload": payload | {"content": text,
                                                   "lines": len(text.splitlines())}})
            swaps += 1
        else:
            out.append(ev)
    return out, swaps


def actual_action(events: list[dict], turn: int) -> dict | None:
    """What the run really did at `turn` — the ground truth every verdict is measured against."""
    index = opening_index(events, turn)
    if index is None:
        return None
    payload = events[index].get("payload")
    return dict(payload) if isinstance(payload, dict) else None


def messages_for(point: DecisionPoint, events: list[dict]) -> list[dict]:
    """The prompt as the model will read it: the leg's recorded system text, then the replay.

    `replay_messages` returns the message list and leaves the system message to its caller,
    which is exactly the seam this needs — the replayed half comes from the transcript and the
    always-on half from what the leg recorded, and neither is re-composed here.
    """
    messages, _last_turn, _records = history.replay_messages(events)
    return [{"role": "system", "content": point.system}, *messages]


def judge(arm: str, actual: dict, proposed: dict) -> dict:
    """One point's verdict, with both action strings so a person can overrule the count.

    The comparison is the engine's own canonical rendering plus the coarser kind match: a
    revision that keeps the kind and rewords the prose is a different finding from one that
    turns a `write_file` into an `ask_user`, and a single boolean would hide which happened.
    """
    same = canon(actual) == canon(proposed)
    verdict = (UNCHANGED if same else CHANGED) if arm == HELD_IN \
        else (PRESERVED if same else DIVERGED)
    return {"verdict": verdict, "same_action": same,
            "same_kind": str(actual.get("kind") or "") == str(proposed.get("kind") or ""),
            "actual": canon(actual), "proposed": canon(proposed)}


def undecidable(point: DecisionPoint, slug: str) -> dict | None:
    """Why this point cannot be re-decided, or None when it can — checked BEFORE any model call.

    Three things make a point undecidable and each is reported as itself rather than as a pass:
    the turn is not in the transcript, the leg never recorded its always-on prompt, or the run
    never read the rule before that turn — in which case the candidate text reaches no byte of
    the prompt and any difference in the answer would be noise presented as an effect.

    Separated from the replay because a caller wants it on its own: surveying a point set for
    decidability must cost nothing, and a second implementation of these checks would be the one
    that drifts from what the replay actually refuses.
    """
    if prefix(point.events, point.turn) is None or actual_action(point.events, point.turn) is None:
        return {"verdict": UNKNOWN,
                "evidence": f"turn {point.turn} is not in this transcript"}
    if not point.system.strip():
        return {"verdict": UNKNOWN,
                "evidence": "this leg never recorded its always-on prompt, and a section is not "
                            "re-composed at read time, so the prompt the model read cannot be "
                            "rebuilt"}
    _rows, swaps = swap_rule(prefix(point.events, point.turn) or [], slug, "")
    if not swaps:
        return {"verdict": UNKNOWN, "swaps": 0,
                "evidence": f"the run never read `{slug}` before turn {point.turn}, so the "
                            f"candidate text reaches no part of this prompt"}
    return None


def replay_point(point: DecisionPoint, *, slug: str, candidate: str, decide: Decide,
                 baseline: str | None = None) -> dict:
    """Re-decide ONE archived turn with the candidate rule text in force.

    An undecidable point is reported as `unknown` with its reason and costs no model call
    (`undecidable`).

    With `baseline` the same point is decided twice, once with the rule's CURRENT text; then
    `attributable` says whether the two answers differ at all, which is the only form in which
    a single-step replay can credit a difference to the revision rather than to everything else
    that has changed since the trace.
    """
    row: dict = {"run": point.run, "turn": point.turn, "arm": point.arm, "note": point.note}
    if (refusal := undecidable(point, slug)) is not None:
        return row | refusal
    rows = prefix(point.events, point.turn) or []
    actual = actual_action(point.events, point.turn) or {}
    swapped, swaps = swap_rule(rows, slug, candidate)
    proposed = decide(messages_for(point, swapped))
    row |= {"swaps": swaps, "between": between(point.events, point.turn)}
    if not str((proposed or {}).get("kind") or ""):
        # A reply that is not an action is not a changed decision: counting it as one would
        # credit the revision with an effect the archive never showed.
        return row | {"verdict": UNKNOWN,
                      "evidence": (proposed or {}).get(NO_DECISION)
                      or "the replayed model's reply carries no action kind, so there is no "
                         "decision to compare"}
    row |= judge(point.arm, actual, proposed)
    if baseline is not None:
        base_rows, _base_swaps = swap_rule(rows, slug, baseline)
        base = decide(messages_for(point, base_rows))
        row |= {"baseline": canon(base), "attributable": canon(base) != row["proposed"]}
    return row


def replay(points: list[DecisionPoint], *, slug: str, candidate: str, decide: Decide,
           baseline: str | None = None) -> dict:
    """Every point re-decided, plus the two-armed totals: `{rule, points, totals}`.

    A dict rather than prose, because the caller that matters is the approval request this
    rides (`rules-review`'s `rule_confirm`), and an operator approving a revision reads the
    arms side by side.
    """
    rows = [replay_point(p, slug=slug, candidate=candidate, decide=decide, baseline=baseline)
            for p in points]
    return {"rule": slug, "points": rows, "totals": totals(rows)}


def totals(rows: list[dict]) -> dict:
    """The arms counted separately — the only summing of these numbers that means anything.

    `held_in.changed` over `held_in.decided` is whether the revision reaches its target;
    `held_out.preserved` over `held_out.decided` is what it costs everywhere else. `unknown` is
    kept out of both denominators and reported on its own, so a set the archive could barely
    answer cannot read as a clean result.
    """
    out: dict = {}
    for arm, hit in ((HELD_IN, CHANGED), (HELD_OUT, PRESERVED)):
        arm_rows = [r for r in rows if r.get("arm") == arm]
        decided = [r for r in arm_rows if r.get("verdict") != UNKNOWN]
        out[arm] = {"points": len(arm_rows), "decided": len(decided),
                    "unknown": len(arm_rows) - len(decided),
                    hit: sum(1 for r in decided if r.get("verdict") == hit),
                    "same_kind": sum(1 for r in decided if r.get("same_kind"))}
    attributable = [r for r in rows if "attributable" in r]
    if attributable:
        out["attributable"] = sum(1 for r in attributable if r["attributable"])
        out["baselined"] = len(attributable)
    return out


def summary(report: dict) -> list[str]:
    """The report as a person reads it: the two arms, then the rows worth opening.

    Kept beside the report rather than in the caller, so the approval request and the command
    cannot render the same numbers two different ways.
    """
    agg = report["totals"]
    held_in, held_out = agg[HELD_IN], agg[HELD_OUT]
    lines = [f"rule `{report['rule']}` replayed over {len(report['points'])} decision points",
             (f"  held-in: {held_in[CHANGED]} of {held_in['decided']} decided actions changed "
              f"({held_in['unknown']} unknown)"),
             (f"  held-out: {held_out[PRESERVED]} of {held_out['decided']} decided actions "
              f"preserved ({held_out['unknown']} unknown)")]
    if "baselined" in agg:
        lines.append(f"  attributable to the revision (differs from the current text): "
                     f"{agg['attributable']} of {agg['baselined']}")
    for row in report["points"]:
        if row["verdict"] == UNKNOWN:
            lines.append(f"  {row['run']} turn {row['turn']} [{row['arm']}]: unknown — "
                         f"{row['evidence']}")
        elif row["verdict"] in (CHANGED, DIVERGED):
            lines.append(f"  {row['run']} turn {row['turn']} [{row['arm']}]: {row['verdict']}")
            lines.append(f"    was:  {row['actual']}")
            lines.append(f"    now:  {row['proposed']}")
    return lines
