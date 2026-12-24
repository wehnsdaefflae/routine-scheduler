"""`rsched rule-replay`: put a candidate rule text to the past decisions it is meant to change.

This module reads the instance (archived transcripts, recorded prompts, the rule's current text)
and calls the model; `engine.loop.rulereplay` does the rest over parsed events and an injected
decider, so it is testable without either.

Which turns to replay is an input, never a guess: nothing in a transcript marks a decision as the
failure a revision targets, so the points arrive as a file naming each one's arm and why.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import schema_guard
from rsched.endpoints import EndpointRegistry
from rsched.endpoints.base import EndpointError
from rsched.endpoints.subcall import subcall
from rsched.engine.loop import rulereplay
from rsched.engine.prompt import promptcapture
from rsched.library import library_docs
from rsched.runs.transcript import read_events

from . import instance


def points_from(spec: Path, routines_home: Path) -> list[rulereplay.DecisionPoint]:
    """The decision points a JSON file of `{routine, run, turn, arm, note}` rows names, each with
    its run's events and recorded prompt. A row whose run is gone still becomes a point: the
    replay reports it `unknown` with the reason, never as a row silently absent.
    """
    rows = json.loads(spec.read_text(encoding="utf-8"))
    out: list[rulereplay.DecisionPoint] = []
    for row in rows if isinstance(rows, list) else []:
        run_dir = routines_home / str(row.get("routine") or "") / "runs" / str(row.get("run") or "")
        out.append(rulereplay.DecisionPoint(
            run=f"{row.get('routine')}:{row.get('run')}", turn=int(row.get("turn") or 0),
            arm=str(row.get("arm") or rulereplay.HELD_IN),
            events=events_of(run_dir), system=system_of(run_dir),
            note=str(row.get("note") or "")))
    return out


def events_of(run_dir: Path) -> list[dict]:
    """A run's parsed transcript rows, plain or gzipped — empty when the run is gone."""
    for name in ("transcript.jsonl", "transcript.jsonl.gz"):
        if (path := run_dir / name).is_file():
            events, _offset = read_events(path)
            return events
    return []


def system_of(run_dir: Path) -> str:
    """The always-on prompt text this leg recorded at boot, in prompt order — empty when it
    recorded none. Never re-composed: that would drain shared stores and write transcript events,
    and would not be the text that was sent.
    """
    sections = promptcapture.read(run_dir)
    return "\n\n".join(row["text"] for row in sections.values() if row.get("text"))


def current_text(rules_home: Path, slug: str) -> str:
    """The rule's text as `read_rule` would hand it to a run — the baseline arm's input."""
    raw = library_docs.read_doc(rules_home, slug)
    return "" if raw is None else library_docs.doc_body(raw).strip()


def model_decider(server: ServerConfig, *, purpose: str) -> rulereplay.Decide:
    """A decider backed by the instance's system model: one call per decision point.

    The replayed messages already carry the contract and the action schema, so the reply comes in
    a live turn's shape. A failed call or a reply with no action in it is `unknown`, never a
    scored decision — and never an exception, which would cost the points already paid for.
    """
    endpoint, ref = EndpointRegistry(server).for_system()

    def decide(messages: list[dict]) -> dict:
        # the model's own reply cap, as a live turn has it: a model that deliberates spends
        # that room before its action, and a smaller cap is an empty reply, not a decision
        try:
            completion = subcall(endpoint, ref, messages, purpose=purpose, kind="rule_replay")
        except EndpointError as exc:
            return {rulereplay.NO_DECISION: f"the replayed call failed: {exc}"}
        if completion.parsed is not None:
            return dict(completion.parsed)
        try:
            return schema_guard.extract_json(completion.text)
        except schema_guard.SchemaViolation:
            return {}

    return decide


def dry_run(points: list[rulereplay.DecisionPoint], slug: str) -> dict:
    """Which of these points the archive can decide at all, spending nothing: a replay's report
    with every verdict either `unknown` plus its reason or `decidable`.
    """
    rows = [{"run": p.run, "turn": p.turn, "arm": p.arm, "note": p.note}
            | (rulereplay.undecidable(p, slug) or {"verdict": "decidable", "evidence":
                                                   "the prompt rebuilds and the rule was read"})
            for p in points]
    return {"rule": slug, "points": rows, "totals": rulereplay.totals(rows)}


def dry_lines(doc: dict) -> list[str]:
    """The survey as a person reads it: how many points each arm can actually answer."""
    agg = doc["totals"]
    out = [f"rule `{doc['rule']}`: {len(doc['points'])} points surveyed, no model call spent"]
    out += [f"  {arm}: {agg[arm]['decided']} of {agg[arm]['points']} decidable "
            f"({agg[arm]['unknown']} unknown)"
            for arm in (rulereplay.HELD_IN, rulereplay.HELD_OUT)]
    out += [f"  {row['run']} turn {row['turn']} [{row['arm']}]: unknown — {row['evidence']}"
            for row in doc["points"] if row["verdict"] == rulereplay.UNKNOWN]
    return out


def cmd_rule_replay(args: argparse.Namespace) -> int:
    """Print the two arms' report; 1 when the points, the candidate or the baseline is missing."""
    server = instance.load_server("server config")
    points = points_from(Path(args.points), server.routines_home)
    if not points:
        print(f"no decision points in {args.points}", file=sys.stderr)
        return 1
    candidate = Path(args.candidate).read_text(encoding="utf-8").strip()
    if not candidate:
        print(f"{args.candidate} holds no candidate text", file=sys.stderr)
        return 1
    render: Callable[[dict], list[str]]
    if args.dry_run:
        doc, render = dry_run(points, args.rule), dry_lines
    else:
        baseline = current_text(server.rules_home, args.rule) if args.baseline else None
        if args.baseline and not baseline:
            print(f"no rule `{args.rule}` in {server.rules_home} to baseline against",
                  file=sys.stderr)
            return 1
        doc = rulereplay.replay(points, slug=args.rule, candidate=candidate,
                                decide=model_decider(server, purpose=f"rule-replay {args.rule}"),
                                baseline=baseline)
        render = rulereplay.summary
    if args.json:
        print(json.dumps(doc, indent=2))
        return 0
    for line in render(doc):
        print(line)
    return 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `rule-replay`."""
    rr = sub.add_parser("rule-replay",
                        help="re-decide past turns with a candidate rule text in force and "
                             "report the held-in and held-out arms apart")
    rr.add_argument("rule", help="the rule's library slug — the prose this replaces")
    rr.add_argument("candidate", help="a file holding the candidate rule text")
    rr.add_argument("--points", required=True,
                    help="a JSON file of decision points: [{routine, run, turn, arm, note}] — "
                         "arm is `held_in` (the targeted failure happened here; the action "
                         "should change) or `held_out` (an ok decision; it should not get worse)")
    rr.add_argument("--baseline", action="store_true",
                    help="decide each point TWICE, once with the rule's current text, so a "
                         "difference can be attributed to the revision rather than to "
                         "everything else that changed since the trace (doubles the calls)")
    rr.add_argument("--dry-run", action="store_true",
                    help="survey which points the archive can decide at all and spend no "
                         "model call")
    rr.add_argument("--json", action="store_true", help="one JSON document instead of lines")
    rr.set_defaults(fn=cmd_rule_replay)
