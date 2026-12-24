"""The MOMENT TEST beside the rate verdict: did a change remove the failure it met? A failure that
REPEATED across the runs before a change is a property of the harness, and whether it came back
is a yes/no two runs a side can answer — where a rate needs `MIN_RUNS` a side of one key.

A signature (`measures/frictions.py`) is CHRONIC when at least `CHRONIC` runs before the change
carry it; afterwards it is `fixed` or `persists`, and one absent before and chronic after was
`introduced`. A window short of `SIDE` runs reaches across the neighbouring change and names it
in `confounded`. A run with no recorded frictions is UNKNOWN: counted on neither side.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from rsched.git import libgit
from rsched.library.recipe_versions import RECIPE_PATHSPECS
from rsched.measures.frictions import SIGNATURE

from .keys import Segment
from .signals import WINDOW

#: Runs before a change that must carry a signature for it to be the harness's, not chance.
CHRONIC = 2
#: Runs each side needs before anything is said.
SIDE = 2

#: The line a recipe commit names its aims on: `Addresses: edit_miss, script:sync`.
ADDRESSES = re.compile(r"^addresses:\s*(.+)$", re.IGNORECASE | re.MULTILINE)


def frictions_of(rec: dict) -> dict | None:
    """The signatures a run recorded, or None when its record carries none — unknown."""
    q = rec.get("quality")
    found = q.get("frictions") if isinstance(q, dict) else None
    return found if isinstance(found, dict) else None


def _gather(segs: list[Segment], first: int, step: int) -> tuple[list[dict], list[str]]:
    """Known runs from segment `first` outward (`step` -1 = back in time, +1 = forward), up to
    `WINDOW`, crossing into the next segment only while fewer than `SIDE` are known — and the
    changes crossed, by the run that opened each.
    """
    runs: list[dict] = []
    crossed: list[str] = []
    j = first
    while 0 <= j < len(segs) and len(runs) < SIDE:
        if j != first:
            crossed.append(str(segs[j if step > 0 else j + 1].runs[0].get("run_id") or ""))
        seg = segs[j].runs if step > 0 else segs[j].runs[::-1]
        for rec in seg:
            if len(runs) >= WINDOW:
                break
            if frictions_of(rec) is not None:
                runs.append(rec)
        j += step
    return (runs if step > 0 else runs[::-1]), crossed


def _present(runs: list[dict]) -> Counter[str]:
    """Per signature, how many of the runs carry it — once a run, however often it happened."""
    return Counter(s for r in runs for s in (frictions_of(r) or {}))


def aims(routine_dir: Path | None, what: list[dict]) -> list[str] | None:
    """The signatures the change's recipe commits say they address, or None when they cannot
    be read (no routine dir, no git, an unknown commit) — unknown, never "none declared".
    """
    recipe = next((w for w in what if w.get("kind") == "recipe"), None)
    if recipe is None:
        return []
    if routine_dir is None or not recipe.get("from") or not recipe.get("to"):
        return None
    done = libgit.git(routine_dir, "log", "--format=%B",
                      f"{recipe['from']}..{recipe['to']}", "--", *RECIPE_PATHSPECS)
    if done.returncode != 0:
        return None
    found: list[str] = []
    for line in ADDRESSES.findall(done.stdout):
        for token in re.split(r"[,\s]+", line.strip()):
            if SIGNATURE.fullmatch(token) and token not in found:
                found.append(token)
    return found


def judge(segs: list[Segment], i: int, what: list[dict],
          routine_dir: Path | None) -> dict:
    """The moment test for the change opening segment `i`: `{status, runs_before, runs_after,
    confounded, chronic, aims}`, plus `fixed`, `persists` and `introduced` once both sides have
    `SIDE` known runs. Each aim the recipe commits declared gets its own verdict — `unfounded`
    when the runs before the change did not repeat it.
    """
    before, back = _gather(segs, i - 1, -1)
    after, ahead = _gather(segs, i, +1)
    b, a = _present(before), _present(after)
    chronic = {s: n for s, n in b.items() if n >= CHRONIC}
    if len(before) < SIDE:
        status = "too few runs"
    elif len(after) < SIDE:
        status = "measuring" if i + len(ahead) >= len(segs) - 1 else "too few runs"
    else:
        status = "judged"

    def row(sig: str) -> dict:
        return {"signature": sig, "before": b.get(sig, 0), "after": a.get(sig, 0)}

    out: dict = {"status": status, "runs_before": len(before), "runs_after": len(after),
                 "confounded": [*back, *ahead], "chronic": [row(s) for s in sorted(chronic)]}
    if status == "judged":
        out["fixed"] = [row(s) for s in sorted(chronic) if not a.get(s)]
        out["persists"] = [row(s) for s in sorted(chronic) if a.get(s)]
        out["introduced"] = [row(s) for s in sorted(a) if s not in b and a[s] >= CHRONIC]
    named = aims(routine_dir, what)
    out["aims"] = None if named is None else [
        {**row(s), "verdict": ("unfounded" if s not in chronic else
                               "measuring" if status != "judged" else
                               "fixed" if not a.get(s) else "persists")}
        for s in named]
    return out
