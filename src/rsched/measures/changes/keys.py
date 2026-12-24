"""A run's BEHAVIOUR KEY — what made it, read from the fingerprint on its usage record — and the
SEGMENTS a routine's runs fall into: maximal stretches of consecutive runs whose keys agree. A
CHANGE is the boundary between two segments (`effects.py`).

The engine release is NOT a component: releases land several a day and are read across the fleet
instead (`fleet.py`). A component's value is a string (`""` is a real value — no effort set) or
None, which is UNKNOWN: it matches any value and is never a change, because a gap in the
evidence is not a change in the routine.
"""

from __future__ import annotations

from typing import NamedTuple

#: The scalar components of a behaviour key; the held rules are the rest.
SCALARS = ("recipe", "config", "model", "model_id", "effort", "deliberation")


class BehaviourKey(NamedTuple):
    """What made a run: each scalar component, and the held rules as `{slug: text hash}`.

    `rules` is None when the run's rules are unknown, so a rule missing from a KNOWN set reads as
    not held while a rule missing from an unknown one reads as nothing at all.
    """

    scalars: dict[str, str | None]
    rules: dict[str, str] | None


class Segment(NamedTuple):
    """Consecutive runs whose keys agree, oldest first, under every component any of them knew."""

    key: BehaviourKey
    runs: list[dict]


def components(rec: dict) -> BehaviourKey:
    """One run's behaviour key. A run rebuilt from history names what it could not recover in
    `fingerprint.unknown`; those components come back None.
    """
    fp = rec.get("fingerprint") or {}
    unknown = set(fp.get("unknown") or ())
    scalars: dict[str, str | None] = {k: None if k in unknown else str(fp.get(k) or "")
                                      for k in SCALARS}
    if "recipe" not in unknown:
        scalars["recipe"] = str(rec.get("recipe_commit") or fp.get("recipe") or "")
    rules = None if "rules" in unknown else {str(k): str(v)
                                             for k, v in (fp.get("rules") or {}).items()}
    return BehaviourKey(scalars, rules)


def agree(a: BehaviourKey, b: BehaviourKey) -> bool:
    """No component known on BOTH sides differs."""
    if any(a.scalars[k] is not None and b.scalars[k] is not None and a.scalars[k] != b.scalars[k]
           for k in SCALARS):
        return False
    return a.rules is None or b.rules is None or a.rules == b.rules


def _merge(rep: BehaviourKey, key: BehaviourKey) -> BehaviourKey:
    """A segment's representative key: every component any of its runs knew."""
    return BehaviourKey(
        {k: rep.scalars[k] if rep.scalars[k] is not None else key.scalars[k] for k in SCALARS},
        rep.rules if rep.rules is not None else key.rules)


def diff(old: BehaviourKey, new: BehaviourKey) -> list[dict]:
    """What changed between two keys, as `{kind, name, from, to}` rows — only components known
    on both sides.
    """
    out = [{"kind": k, "name": "", "from": old.scalars[k], "to": new.scalars[k]} for k in SCALARS
           if old.scalars[k] is not None and new.scalars[k] is not None
           and old.scalars[k] != new.scalars[k]]
    if old.rules is not None and new.rules is not None:
        out += [{"kind": "rule", "name": slug,
                 "from": old.rules.get(slug, ""), "to": new.rules.get(slug, "")}
                for slug in sorted({*old.rules, *new.rules})
                if old.rules.get(slug, "") != new.rules.get(slug, "")]
    return out


def segments(runs: list[dict]) -> list[Segment]:
    """A routine's runs, oldest first, cut where the behaviour key changes."""
    segs: list[Segment] = []
    for rec in runs:
        key = components(rec)
        if segs and agree(segs[-1].key, key):
            segs[-1] = Segment(_merge(segs[-1].key, key), [*segs[-1].runs, rec])
        else:
            segs.append(Segment(key, [rec]))
    return segs


def reconstructed(runs: list[dict]) -> bool:
    """Was any of these runs rebuilt from history rather than recorded as it ran?"""
    return any((r.get("fingerprint") or {}).get("source") == "reconstructed" for r in runs)


def engine(rec: dict) -> str:
    """The engine release a run ran on, or `""` when its record does not say."""
    return str((rec.get("fingerprint") or {}).get("engine") or "")


def version_key(v: str) -> tuple:
    """An engine release as a sortable tuple (`0.398.0` after `0.39.10`)."""
    return tuple(int(p) if p.isdigit() else 0 for p in v.split("."))


def engines(runs: list[dict]) -> list[str]:
    """The releases a run window spans, oldest first."""
    return sorted({engine(r) for r in runs} - {""}, key=version_key)
