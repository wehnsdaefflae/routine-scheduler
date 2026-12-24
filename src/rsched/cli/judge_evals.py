"""`rsched judge-evals`: the claim judge measured on its own past objections.

`collect` adds every objection in the retained runs to the eval set, which a person labels on the
Stats page. `score` re-asks a judge model the labelled cases and records how often it agrees with
the person — the pass a model needs before it judges a routine. `sample` re-asks some cases and
records nothing. The model answers through the verifier's own call, so it is asked what a run asks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable

from rsched.config import ServerConfig
from rsched.config.base import role_default_model
from rsched.endpoints import EndpointRegistry
from rsched.engine.finish import judgecases, verifier
from rsched.measures import judgeevals
from rsched.runs.transcript import read_events

from . import instance

#: Does the judge find a case's claim supported? None when it gave no answer.
Ask = Callable[[dict], bool | None]


def collect(server: ServerConfig) -> tuple[int, int]:
    """(cases found, cases new) over every routine's and conversation's retained runs."""
    found: list[dict] = []
    for home in (server.routines_home, server.conversations_home):
        for path in sorted(home.glob("*/runs/*/transcript.jsonl*")) if home.is_dir() else []:
            run_id = f"{path.parent.parent.parent.name}:{path.parent.name}"
            try:
                events, _ = read_events(path)
            except (OSError, ValueError):
                continue
            found += judgecases.from_events(run_id, events)
    return len(found), judgeevals.add_cases(server.routines_home, found)


def judge(server: ServerConfig, model: str) -> tuple[str, Ask]:
    """The catalog name of the judge — `model`, else the instance's `tool_call` default — and how
    to ask it a case.
    """
    name = model or role_default_model(server, "tool_call")[0]
    endpoint, ref = EndpointRegistry(server).resolve(name)

    def ask(case: dict) -> bool | None:
        claim = [{"id": case["claim"]["id"], "text": case["claim"]["text"]}]
        verdicts, _completion = verifier.ask(endpoint, ref, claim, case["summary"],
                                             case["tail"], case["actions"],
                                             purpose="judge-evals · re-ask a past claim")
        if verdicts is None:
            return None
        return not verifier.refutations(verdicts, claim)

    return name, ask


def answers(cases: list[dict], labelled: dict[str, dict], ask: Ask) -> dict[str, bool]:
    """A judge's answer on every decisively labelled case, the only ones a score reads."""
    return {c["id"]: a for c in cases if (labelled.get(c["id"]) or {}).get("label")
            in ("judge", "run") and (a := ask(c)) is not None}


def _collect(server: ServerConfig) -> int:
    found, new = collect(server)
    print(f"{found} judge objections in the retained runs, {new} new to the set "
          f"({len(judgeevals.read_cases(server.routines_home))} cases in all)")
    return 0


def _score(server: ServerConfig, args: argparse.Namespace) -> int:
    """Record and print one scoring; 0 only on a pass."""
    home = server.routines_home
    labelled = judgeevals.labels(home)
    name, ask = judge(server, args.model)
    result = judgeevals.score(answers(judgeevals.read_cases(home), labelled, ask), labelled)
    row = judgeevals.record_score(home, name, result)
    print(json.dumps(row) if args.json else
          f"{name}: agrees with the person on {row['agreed']} of {row['labelled']} labelled "
          f"cases ({row['agreement']:.0%}) — {'PASS' if row['passed'] else 'NOT a pass'} "
          f"(needs {judgeevals.PASS_AGREEMENT:.0%} over at least {judgeevals.MIN_LABELLED})")
    return 0 if row["passed"] else 1


def _sample(server: ServerConfig, args: argparse.Namespace) -> int:
    """Re-ask a seeded, reproducible pick of the set, labelled or not."""
    name, ask = judge(server, args.model)
    picked = sorted(judgeevals.read_cases(server.routines_home),
                    key=lambda c: hashlib.sha256(f"{args.seed}:{c['id']}".encode()).hexdigest())
    now = {True: "supported", False: "refuted", None: "no answer"}
    # every case in the set is an objection, so each one was refuted then
    rows = [{"case": c["id"], "then": "refuted", "now": now[ask(c)]} for c in picked[:args.n]]
    still = sum(1 for r in rows if r["now"] == "refuted")
    print(json.dumps({"model": name, "cases": rows}) if args.json else
          f"{name}: of {len(rows)} past objections, {still} would be raised again now")
    return 0


def cmd_judge_evals(args: argparse.Namespace) -> int:
    """Run one verb; its exit code is the command's."""
    server = instance.load_server("config")
    if args.verb == "collect":
        return _collect(server)
    return _score(server, args) if args.verb == "score" else _sample(server, args)


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `judge-evals`."""
    je = sub.add_parser("judge-evals", help="collect, score and sample the claim judge's past "
                                            "calls (the judge eval set)")
    je.add_argument("verb", choices=("collect", "score", "sample"))
    je.add_argument("--model", default="", help="a catalog model name (default: the instance's "
                                                "tool_call model)")
    je.add_argument("--n", type=int, default=10, help="sample: how many cases to re-ask")
    je.add_argument("--seed", type=int, default=0, help="sample: which cases (reproducible)")
    je.add_argument("--json", action="store_true", help="one JSON document instead of a line")
    je.set_defaults(fn=cmd_judge_evals)
