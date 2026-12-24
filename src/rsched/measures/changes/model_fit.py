"""How each MODEL did on a routine — its runs grouped by what served them: the main model by
catalog name and by provider id (`model_id`), its effort, the deliberation level. One routine's
runs on one model say how THAT model did, so the groups are comparable only once a routine has
run on more than one.

Every number is the same per-run signal the change verdicts use (`signals.py`), so a group's
"met 0.92" and a change's "met_rate 0.92 → 0.95" mean one thing.
"""

from __future__ import annotations

from pathlib import Path

from .effects import routine_runs
from .keys import components
from .signals import BY_NAME, aggregate, run_signals

#: The signals a model's fit is read on — correctness and completeness first, then cost.
FIT_SIGNALS = ("failed", "met_rate", "unmet", "disputed", "interventions", "volume", "turns",
               "elapsed_s")


def model_fit(routines_home: Path, slug: str) -> list[dict]:
    """`[{model, model_id, effort, deliberation, runs, rebuilt, last, <signal>: value,
    …}]`, most runs first. A component a rebuilt run could not recover is None (unknown) — its
    runs group apart from the runs that know it, never into the "" a real value is — and
    `rebuilt` counts the group's runs that came from history.
    """
    groups: dict[tuple, list[dict]] = {}
    for rec in routine_runs(routines_home).get(slug, []):
        scalars = components(rec).scalars
        key = tuple(scalars[k] for k in ("model", "model_id", "effort", "deliberation"))
        groups.setdefault(key, []).append(rec)
    out = []
    for (model, model_id, effort, deliberation), recs in groups.items():
        values = [run_signals(r) for r in recs]
        out.append({"model": model, "model_id": model_id, "effort": effort,
                    "deliberation": deliberation, "runs": len(recs),
                    "rebuilt": sum(1 for r in recs
                                   if r["fingerprint"].get("source") == "reconstructed"),
                    "last": str(recs[-1].get("ts") or ""),
                    **{name: aggregate(values, BY_NAME[name]) for name in FIT_SIGNALS}})
    return sorted(out, key=lambda g: (-g["runs"], str(g["model"] or g["model_id"] or "")))
