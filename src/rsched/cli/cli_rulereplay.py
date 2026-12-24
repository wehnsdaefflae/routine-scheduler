"""`rsched rule-replay` — put a candidate rule text to the decisions it is meant to change.

The THIN half of the rule replay: this module is the only part that reads the live instance's
homes (a routine's archived transcripts, the always-on prompt each leg recorded, the rule's
current text in the library) and the only part that reaches a model. It does nothing with what
it reads except hand parsed event rows and an injected decider to `engine/rulereplay`. That
split is what makes the replay testable — the suite may not touch the live homes
(`tests/production_guard`) and may not spend a model call, so the logic has to be reachable
without either, and the reading has to be trivial enough to need no test of its own.

WHICH turns to replay is an input, never a guess. A HELD-IN point is a turn where the failure
the revision targets actually happened, and nothing in a transcript marks that: somebody — the
reviewing routine, the operator, a change read model holding a measured effect — decides it.
So the point set arrives as a file, one row per decision point with the arm it belongs to and
the note saying why it is evidence. The command's job is to rebuild those prompts faithfully,
swap the text, ask again, and report the two arms apart.

`--dry-run` answers the question that must never cost a model call: of these points, how many
can the archive actually decide? A point whose run never read the rule, whose leg recorded no
prompt, or whose turn has rotated out of `runs/` is unknown, and a set that is mostly unknown
should be re-chosen rather than paid for.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

from rsched.config import load_server_config
from rsched.core import schema_guard
from rsched.endpoints import EndpointRegistry
from rsched.endpoints.base import EndpointError
from rsched.endpoints.subcall import subcall
from rsched.engine.loop import rulereplay
from rsched.engine.prompt import promptcapture
from rsched.library import library_docs
from rsched.runs.transcript import read_events


def points_from(spec: Path, routines_home: Path) -> list[rulereplay.DecisionPoint]:
    """The point set as the pure replay needs it, read from a JSON file of rows:

        [{"routine": "slug", "run": "20261201-120000", "turn": 14,
          "arm": "held_in", "note": "shipped a fix it had not verified"}]

    Each row is turned into a `DecisionPoint` carrying that run's parsed events and the
    always-on prompt its leg recorded. A row whose run directory is gone still becomes a point:
    the replay reports it `unknown` with the reason, which is the honest answer and the one a
    caller must see rather than a row silently absent from the result.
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
    """A run's parsed transcript rows — empty when the run has rotated out of `runs/`.

    A rotated transcript (`.jsonl.gz`) counts: retention gzips the older ones and the reader
    takes either, so the window is runs rather than whatever retention has not compressed yet.
    """
    for name in ("transcript.jsonl", "transcript.jsonl.gz"):
        if (path := run_dir / name).is_file():
            events, _offset = read_events(path)
            return events
    return []


def system_of(run_dir: Path) -> str:
    """The always-on prompt text this leg recorded at boot, joined in prompt order.

    Read back rather than re-composed, and empty when nothing was captured: building a section
    now would drain shared stores and write transcript events, and would not be the text that
    was sent anyway. The replay turns an empty one into `unknown` saying so.
    """
    sections = promptcapture.read(run_dir)
    return "\n\n".join(row["text"] for row in sections.values() if row.get("text"))


def current_text(rules_home: Path, slug: str) -> str:
    """The rule's text as it stands — the baseline arm's input, and the one the library serves.

    Read through the library's own reader, so a rule whose frontmatter is unusual reaches the
    replay exactly as `read_rule` would have handed it to a run.
    """
    raw = library_docs.read_doc(rules_home, slug)
    return "" if raw is None else library_docs.doc_body(raw).strip()


def model_decider(server, *, purpose: str) -> rulereplay.Decide:
    """A decider backed by the instance's system model — the one model call per decision point.

    The replayed message list already carries the harness contract and the action schema in its
    system message, because that is the prompt the run actually read; so the reply is asked for
    in exactly the shape a live turn replies in, and one JSON object is pulled out of it
    (`schema_guard.extract_json`, which tolerates the fences a model wraps JSON in). A reply
    that parses to no action is handed on as-is: the replay reports it `unknown` rather than
    scoring it, since a non-answer is not a changed decision. A call that FAILS is the same
    `unknown`, with the failure as its evidence — one point's error must not cost the points
    already paid for.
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
            return {}            # an unparseable reply is `unknown`, never a scored decision

    return decide


def dry_run(points: list[rulereplay.DecisionPoint], slug: str) -> dict:
    """What the archive can decide about these points, spending nothing.

    Same shape as a replay's report so one renderer reads both, with every point's verdict
    either `unknown` plus its reason or the placeholder `decidable` — never a pass, because
    nothing was decided.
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


def cmd_rule_replay(args) -> int:
    server, problems = load_server_config()
    # A DIAGNOSTIC goes to stderr and the report to stdout, so `--json` is a document a pipe can
    # parse — the sibling command (`cli_gatereplay`) measured what happens otherwise: one
    # config-problem line on stdout stopped a 90 KB document from being JSON at character 0.
    for line in problems:
        print(f"server config: {line}", file=sys.stderr)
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


def add_parser(sub) -> None:
    """Register `rule-replay` on the CLI's subparsers — called from `cli.main`."""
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
