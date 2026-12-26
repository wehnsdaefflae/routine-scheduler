"""`rsched gate-replay`: what the deterministic gates would have done over archived runs.

The gates are the reminder patterns, the stage exit checks and the rule assists — the routine's
own, or a candidate pattern (`--regex`) or rule (`--rule`) nobody has adopted yet. This module
reads the instance; `readmodels.gatereplay` and `gatereplay_assists` decide, over parsed event
rows alone, so they are testable without a live home.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from rsched.config import ServerConfig, load_routine
from rsched.engine.finish import exitchecks
from rsched.library import assists as assists_lib
from rsched.readmodels import gatereplay, gatereplay_assists
from rsched.reminders import curated, liveset, store
from rsched.runs.transcript import read_events

from . import instance

#: How many of a routine's runs are replayed when the caller names no number. Enough to show a
#: pattern's behaviour, small enough to answer while someone waits.
DEFAULT_RUNS = 20


def transcripts(routine_dir: Path, limit: int) -> list[Path]:
    """The newest `limit` run transcripts of this routine, oldest first — every one for 0.
    A transcript retention has gzipped counts like any other.
    """
    runs = routine_dir / "runs"
    if not runs.is_dir():
        return []
    found = sorted((p for p in runs.glob("*/transcript.jsonl*") if p.is_file()),
                   key=lambda p: p.parent.name)
    return found[-limit:] if limit > 0 else found


def declared_checks(routine_dir: Path) -> list[dict]:
    """Every `outputs:` declaration of every stage module, each tagged with its stage — read by
    the engine's own reader, so an unparseable stage contributes nothing, as in a live finish.
    """
    stages = routine_dir / "stages"
    out: list[dict] = []
    for module in sorted(stages.glob("*.md")) if stages.is_dir() else []:
        stage = module.stem
        out += [check | {"stage": stage} for check in exitchecks.declared(routine_dir, stage)]
    return out


def candidates(specs: list[str]) -> list[store.Reminder]:
    """`--regex kind=pattern` arguments as reminders to replay — a pattern nobody has curated.

    The id is the spec itself, so the report names the pattern that produced each fire; a spec
    with no `kind=` prefix is an `action` pattern, the kind that can hold.
    """
    out: list[store.Reminder] = []
    for spec in specs:
        kind, _, pattern = spec.partition("=")
        if not pattern:
            kind, pattern = store.DEFAULT_KIND, spec
        out.append(store.Reminder(id=f"candidate:{spec}", regex=pattern,
                                  description="a candidate pattern, not curated",
                                  scope="local", created_run="", stats={},
                                  kind=store.read_kind(kind)))
    return out


def live_reminders(routine_dir: Path, libraries_home: Path) -> list[store.Reminder]:
    """The set a run of this routine would hold, formed by the engine's own union."""
    return liveset.active(routine_dir, curated.reminders_home(libraries_home), "local")


def rule_assists(server: ServerConfig, routine_dir: Path,
                 candidate_rules: list[str]) -> list[assists_lib.Assist]:
    """The assists of the rules this routine holds, plus those of each candidate rule named."""
    cfg, _problems = load_routine(routine_dir)
    held = list(cfg.rules or []) if cfg else []
    try:
        return assists_lib.for_rules(server.rules_home,
                                     list(dict.fromkeys([*held, *candidate_rules])))
    except OSError:
        return []


def replay_routine(routine_dir: Path, *, limit: int = DEFAULT_RUNS,
                   reminders: list[store.Reminder] | None = None,
                   checks: list[dict] | None = None,
                   assists: list[assists_lib.Assist] | None = None,
                   server: ServerConfig | None = None) -> dict:
    """One report per archived run, each kept whole so a fire can be read where it happened, plus
    the totals across all of them. `server` lets the assist replay read a util's declared
    informational exits, as the live failure tally does.
    """
    callee = SimpleNamespace(server=server, routine=SimpleNamespace(dir=routine_dir))
    runs: list[dict] = []
    for path in transcripts(routine_dir, limit):
        events, _offset = read_events(path)
        report = gatereplay.replay(events, reminders=reminders, checks=checks)
        report["assists"] = gatereplay_assists.replay(events, list(assists or []), callee)
        runs.append({"run": path.parent.name, "transcript": str(path), **report})
    return {"routine": routine_dir.name, "runs": runs, "totals": totals(runs)}


def totals(runs: list[dict]) -> dict:
    """Fires and would-be holds per reminder over every replayed run, the exit-check verdict
    counts, and the assists' own totals.
    """
    per: dict[str, dict] = {}
    for run in runs:
        for row in run["reminders"]:
            agg = per.setdefault(row["id"], {"id": row["id"], "kind": row["kind"],
                                             "regex": row["regex"], "fires": 0, "holds": 0,
                                             "runs": 0})
            agg["fires"] += row["fire_count"]
            agg["holds"] += row["hold_count"]
            agg["runs"] += 1 if row["fire_count"] else 0
    verdicts: dict[str, int] = {}
    for run in runs:
        for row in run["exit_checks"]:
            verdicts[row["verdict"]] = verdicts.get(row["verdict"], 0) + 1
    return {"turns": sum(int(r["turns"]) for r in runs), "runs": len(runs),
            "reminders": sorted(per.values(), key=lambda r: (-int(r["holds"]),
                                                             -int(r["fires"]), str(r["id"]))),
            "check_verdicts": verdicts,
            "assists": gatereplay_assists.totals([r.get("assists") or [] for r in runs])}


def _assist_line(row: dict) -> str:
    """One assist's total: what it would have done against what it did, or why it was not
    replayed.
    """
    head = f"  assist {row['key']} ({row['predicate']}): "
    if row.get("performs"):
        head += f"performs `{row['performs']}`; "
    if not row["replayed"]:
        return head + f"not replayed — {row['why']}; fired in {row['did']} of {row['runs']} runs"
    would = "would have performed it in" if row.get("performs") else "would fire in"
    return (head + f"{would} {row['would']}, did in {row['did']} of {row['runs']} runs — "
            f"{row['gained']} gained, {row['lost']} lost"
            + (f" (partial: {row['why']})" if row.get("why") else ""))


def lines(doc: dict) -> list[str]:
    """The report as a person reads it — the totals, then the runs a fire actually came from."""
    agg = doc["totals"]
    out = [f"{doc['routine']}: {agg['runs']} runs, {agg['turns']} turns replayed"]
    out += [f"  {row['id']} ({row['kind']}) /{row['regex']}/ — {row['fires']} fires, "
            f"{row['holds']} would have held, in {row['runs']} of {agg['runs']} runs"
            for row in agg["reminders"]]
    out += [_assist_line(row) for row in agg["assists"]]
    if agg["check_verdicts"]:
        out.append("  exit checks: " + ", ".join(
            f"{verdict} {count}" for verdict, count in sorted(agg["check_verdicts"].items())))
    for run in doc["runs"]:
        held = [f for row in run["reminders"] for f in row["fires"] if f["would_hold"]]
        refuted = [r for r in run["exit_checks"] if r["verdict"] == gatereplay.REFUTED]
        if held or refuted:
            out.append(f"  {run['run']}: {len(held)} holds, {len(refuted)} refutations")
            out += [f"    hold on turn {f['turn']}: {f['action']}" for f in held]
            out += [f"    refuted [{r.get('stage') or ''}]: {r['evidence']}" for r in refuted]
    return out


def cmd_gate_replay(args: argparse.Namespace) -> int:
    """Print the replay report; 1 when the routine does not exist."""
    server = instance.load_server("server config")
    routine_dir = server.routines_home / args.routine
    if not (routine_dir / "routine.yaml").exists():
        print(f"no routine `{args.routine}` under {server.routines_home}", file=sys.stderr)
        return 1
    reminders = (candidates(args.regex) if args.regex
                 else live_reminders(routine_dir, server.libraries_home))
    doc = replay_routine(routine_dir, limit=args.runs, reminders=reminders,
                         checks=declared_checks(routine_dir), server=server,
                         assists=rule_assists(server, routine_dir, args.rule))
    if args.json:
        print(json.dumps(doc, indent=2))
        return 0
    for line in lines(doc):
        print(line)
    return 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `gate-replay`."""
    gr = sub.add_parser("gate-replay",
                        help="replay reminder patterns and stage exit checks over a routine's "
                             "archived runs and report what each would have done")
    gr.add_argument("routine", help="routine slug (under routines_home)")
    gr.add_argument("--runs", type=int, default=DEFAULT_RUNS,
                    help=f"how many of the newest runs to replay (default {DEFAULT_RUNS}; "
                         f"0 for every retained run)")
    gr.add_argument("--regex", action="append", default=[], metavar="KIND=PATTERN",
                    help="replay a CANDIDATE pattern instead of the routine's live set — "
                         "`action=^util:git push`, repeatable; a bare pattern is an `action` one")
    gr.add_argument("--rule", action="append", default=[], metavar="SLUG",
                    help="replay a library rule's assists as if the routine held it — a "
                         "CANDIDATE binding, repeatable")
    gr.add_argument("--json", action="store_true", help="one JSON document instead of lines")
    gr.set_defaults(fn=cmd_gate_replay)
