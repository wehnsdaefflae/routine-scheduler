"""The routine's OUTCOME — what it exists to produce for its principal — measured each run.

A NUMBER, every run, that the routine cannot talk its way around. The declaration is config
(`outcome:` in routine.yaml, `config/outcome.py`), so no run can redefine its own success; the
computation is the routine's own `scripts/outcome.py`, which prints `{<measure id>: <number>}`
on its last line and is run after the last turn, in the run's jail, with no secret. The engine
checks only the SHAPE of what was printed; a failure records `{"error": …}`, never a zero.
"""

from __future__ import annotations

import json

from rsched.config import RoutineConfig
from rsched.engine.loop.run_context import RunContext
from rsched.execution import scripts
from rsched.sandbox import sandbox

SCRIPT = "outcome"
#: A results script reads local state; a minute is generous, and a run's end must not hang on it.
TIMEOUT_S = 60


def declared(cfg: RoutineConfig) -> list[dict]:
    """The routine's declared measures (config/outcome.py), [] when it declares none."""
    contract = cfg.outcome
    return [m.model_dump() for m in contract.measures] if contract else []


def parse(stdout: str, measures: list[dict]) -> dict:
    """`{"values": {...}}` from the script's last JSON line, `absent` beside it for a measure
    the run could not compute, or `{"error": …}` when the reading holds no number at all.

    A measure can be honestly absent — a median over a day with no send, a ratio with a zero
    denominator — and a routine told to print a number anyway would print a lie its ranker
    reads as a perfect score. So an absent measure costs its OWN reading and no other: the
    numbers the script did print are recorded, and the ids it could not are named in `absent`
    for a reader to see. A reading with nothing in it is still an error, because no number was
    measured and there is nothing to keep.
    """
    lines = [ln for ln in stdout.strip().splitlines() if ln.strip()]
    try:
        obj = json.loads(lines[-1]) if lines else None
    except ValueError:
        obj = None
    if not isinstance(obj, dict):
        return {"error": "scripts/outcome.py printed no JSON object on its last line"}
    values: dict[str, float] = {}
    absent: list[str] = []
    for m in measures:
        v = obj.get(m["id"])
        if isinstance(v, int | float) and not isinstance(v, bool):
            values[m["id"]] = v
        else:
            absent.append(m["id"])
    if not values:
        return {"error": f"no number for {', '.join(absent)}"}
    return {"values": values, **({"absent": absent} if absent else {})}


def measure(ctx: RunContext) -> dict | None:
    """Run the routine's results script once; None when it declares no outcome."""
    measures = declared(ctx.routine)
    if not measures:
        return None
    home = ctx.routine.dir
    if not scripts.exists(home, SCRIPT):
        return {"error": "the routine declares an outcome but has no scripts/outcome.py"}
    code, out, err = scripts.run_script(
        home, SCRIPT, [], policy=sandbox.policy_for_ctx(ctx),
        libraries_home=ctx.server.libraries_home, env_secrets={}, timeout=TIMEOUT_S)
    if code != 0:
        return {"error": f"scripts/outcome.py exited {code}: {(err or out).strip()[-300:]}"}
    return parse(out, measures)
