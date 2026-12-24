"""`rsched judge-evals` — the claim judge measured on its own past calls (D259 item 2, D266 item 1).

The THIN half: the only part that reads the live homes and calls a model. The cases are built
by `engine/finish/judgecases.py` (pure) and kept by `rsched/measures/judgeevals.py`; a person labels
them on the Stats page. Three verbs:

- `collect` — add every judge objection in the retained run archives to the set.
- `score [--model NAME]` — re-ask a judge model every case a person labelled, through the
  verifier's own call (`verifier.ask`), and record how often it agrees with the person. Exit 0
  only on a pass: a judge model is switched only after it passes here, and `rsched validate`
  names a routine whose judge model never has.
- `sample [--n N] [--model NAME]` — re-ask N cases, labelled or not, and report how many
  objections the model raises NOW against the judge that raised every one of them THEN —
  the verifier half of the offline gate replay. Records nothing.

`--model` is a catalog name; without it, the instance's default for the `tool_call` role, which
is the model every routine that leaves the role unset judges its finishes with.
"""

from __future__ import annotations

import hashlib
import json
import sys

from rsched.config import load_server_config
from rsched.config.base import role_default_model
from rsched.endpoints import EndpointRegistry
from rsched.engine.finish import judgecases, verifier
from rsched.measures import judgeevals
from rsched.runs.transcript import read_events


def collect(server) -> tuple[int, int]:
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


def judge(server, model: str):
    """`(name, ask)`: the catalog model and a function `case -> supported? | None`."""
    name = model or role_default_model(server, "tool_call")[0]
    endpoint, ref = EndpointRegistry(server).resolve(name)

    def ask(case: dict) -> bool | None:
        claim = [{"id": case["claim"]["id"], "text": case["claim"]["text"]}]
        verdicts, _completion = verifier.ask(endpoint, ref, claim, case["summary"],
                                             case["tail"], case["actions"],
                                             purpose="judge-evals · re-ask a past claim")
        if verdicts is None:
            return None                 # no answer is no agreement either way
        return not verifier.refutations(verdicts, claim)

    return name, ask


def answers(cases: list[dict], labelled: dict[str, dict], ask) -> dict[str, bool]:
    """A judge's answer on every DECISIVELY labelled case — the only ones a score reads."""
    return {c["id"]: a for c in cases if (labelled.get(c["id"]) or {}).get("label")
            in ("judge", "run") and (a := ask(c)) is not None}


def cmd_judge_evals(args) -> int:
    server, problems = load_server_config()
    for pr in problems:
        print(f"config: {pr}", file=sys.stderr)
    home = server.routines_home
    if args.verb == "collect":
        found, new = collect(server)
        print(f"{found} judge objections in the retained runs, {new} new to the set "
              f"({len(judgeevals.read_cases(home))} cases in all)")
        return 0
    cases = judgeevals.read_cases(home)
    name, ask = judge(server, args.model)
    if args.verb == "score":
        labelled = judgeevals.labels(home)
        row = judgeevals.record_score(home, name, judgeevals.score(answers(cases, labelled, ask),
                                                                   labelled))
        print(json.dumps(row) if args.json else
              f"{name}: agrees with the person on {row['agreed']} of {row['labelled']} labelled "
              f"cases ({row['agreement']:.0%}) — {'PASS' if row['passed'] else 'NOT a pass'} "
              f"(needs {judgeevals.PASS_AGREEMENT:.0%} over at least {judgeevals.MIN_LABELLED})")
        return 0 if row["passed"] else 1
    picked = sorted(cases, key=lambda c: hashlib.sha256(f"{args.seed}:{c['id']}".encode())
                    .hexdigest())[:args.n]     # a seeded, reproducible pick of the set
    now = {True: "supported", False: "refuted", None: "no answer"}
    rows = [{"case": c["id"], "then": "refuted", "now": now[ask(c)]} for c in picked]
    still = sum(1 for r in rows if r["now"] == "refuted")
    print(json.dumps({"model": name, "cases": rows}) if args.json else
          f"{name}: of {len(rows)} past objections, {still} would be raised again now")
    return 0


def add_parser(sub) -> None:
    """Register `judge-evals` on the CLI's subparsers — called from `cli.main`."""
    je = sub.add_parser("judge-evals", help="collect, score and sample the claim judge's past "
                                            "calls (the judge eval set)")
    je.add_argument("verb", choices=("collect", "score", "sample"))
    je.add_argument("--model", default="", help="a catalog model name (default: the instance's "
                                                "tool_call model)")
    je.add_argument("--n", type=int, default=10, help="sample: how many cases to re-ask")
    je.add_argument("--seed", type=int, default=0, help="sample: which cases (reproducible)")
    je.add_argument("--json", action="store_true", help="one JSON document instead of a line")
    je.set_defaults(fn=cmd_judge_evals)
