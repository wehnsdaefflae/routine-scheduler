"""`rsched gate-replay` — replay the deterministic gates over a routine's archived runs.

Reminder patterns, stage exit checks and the rule assists (`readmodels/gatereplay_assists.py`) of
the rules the routine holds, or of a candidate rule named with `--rule`.

The THIN half of the offline replay: this module is the only part that reads the live instance's
homes, and it does nothing with what it reads except hand parsed event rows to
`engine/gatereplay`. That split is deliberate and is what makes the replay testable — the suite
may not touch the live homes (`tests/production_guard`), so the logic has to be reachable
without them and the reading has to be trivial enough to need no test of its own.

What it answers, per archived run and summed over them: which reminders would have fired and
which of those fires would have HELD a turn, and what each stage's declared `outputs:` check
would have said. A candidate pattern can be replayed before it is curated anywhere
(`--regex action=^util:git push`), which is the regression suite the decision asked for: change
a pattern, replay it over the runs that already happened, read the holds it gains and loses.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from rsched.config import load_routine, load_server_config
from rsched.engine.finish import exitchecks
from rsched.library import assists as assists_lib
from rsched.readmodels import gatereplay, gatereplay_assists
from rsched.reminders import curated, liveset, store
from rsched.runs.transcript import read_events

#: How many of a routine's runs are replayed when the caller names no number. Enough to show a
#: pattern's behaviour, small enough to answer while someone waits.
DEFAULT_RUNS = 20


def transcripts(routine_dir: Path, limit: int) -> list[Path]:
    """The newest `limit` run transcripts of this routine, oldest first.

    A rotated transcript (`.jsonl.gz`) counts: retention gzips the older ones and the reader
    takes either, so the window is runs rather than whatever retention has not compressed yet.
    """
    runs = routine_dir / "runs"
    if not runs.is_dir():
        return []
    found = sorted((p for p in runs.glob("*/transcript.jsonl*") if p.is_file()),
                   key=lambda p: p.parent.name)
    return found[-limit:] if limit > 0 else found


def declared_checks(routine_dir: Path) -> list[dict]:
    """Every `outputs:` declaration of every stage module, each tagged with its stage.

    Read through the engine's own reader (`exitchecks.declared`), so a stage whose frontmatter
    does not parse contributes nothing here exactly as it contributes nothing to a live finish.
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
    """The set a run of this routine would hold — its own reminders plus the curated ones that
    reach it, formed by the store itself so the replay never sees a different union than a run.
    """
    return liveset.active(routine_dir, curated.reminders_home(libraries_home), "local")


def rule_assists(server, routine_dir: Path, candidates: list[str]) -> list:
    """The assists of the rules this routine HOLDS, plus those of each CANDIDATE rule named —
    read through the store a run loads them with (`assists.for_rules`).
    """
    cfg, _problems = load_routine(routine_dir)
    held = list(cfg.rules or []) if cfg else []
    try:
        return assists_lib.for_rules(server.rules_home, list(dict.fromkeys([*held, *candidates])))
    except OSError:
        return []


def replay_routine(routine_dir: Path, *, limit: int = DEFAULT_RUNS,
                   reminders: list[store.Reminder] | None = None,
                   checks: list[dict] | None = None, assists: list | None = None,
                   server=None) -> dict:
    """One report per archived run, plus the totals per reminder across all of them.

    The per-run reports are kept whole: a fire is only interesting with the turn and the action
    it fired on, and a total alone cannot say which run to go and read. `server` lets the assist
    replay read a util's declared informational exits, as the live failure tally does.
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
    """Fires and would-be holds per reminder over every replayed run, plus the verdict counts.

    The number a curator acts on: one run says nothing about a pattern, and a pattern that holds
    a turn in every run is a different finding from one that held once.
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


def lines(doc: dict) -> list[str]:
    """The report as a person reads it — the totals, then the runs a fire actually came from."""
    agg = doc["totals"]
    out = [f"{doc['routine']}: {agg['runs']} runs, {agg['turns']} turns replayed"]
    out += [f"  {row['id']} ({row['kind']}) /{row['regex']}/ — {row['fires']} fires, "
            f"{row['holds']} would have held, in {row['runs']} of {agg['runs']} runs"
            for row in agg["reminders"]]
    for row in agg["assists"]:
        out.append(f"  assist {row['key']} ({row['predicate']}): " + (
            f"would fire in {row['would']}, did in {row['did']} of {row['runs']} runs — "
            f"{row['gained']} gained, {row['lost']} lost"
            + (f" (partial: {row['why']})" if row.get("why") else "") if row["replayed"]
            else f"not replayed — {row['why']}; fired in {row['did']} of {row['runs']} runs"))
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


def cmd_gate_replay(args) -> int:
    server, problems = load_server_config()
    # A DIAGNOSTIC goes to stderr and the report to stdout, so `--json` is a document a pipe can
    # parse. Measured rather than assumed: run against a real archived transcript from a jailed
    # shell, the config loader reports an unreadable config, and with that line on stdout the
    # 90 KB document in front of it stopped being JSON — `json.load` raised on character 0. The
    # sibling commands print their problems to stdout, which has the same consequence for their
    # own `--json`; that is reported rather than changed here.
    for line in problems:
        print(f"server config: {line}", file=sys.stderr)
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


def add_parser(sub) -> None:
    """Register `gate-replay` on the CLI's subparsers — called from `cli.main`."""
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
