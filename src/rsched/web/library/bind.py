"""Binding ONE library rule to MANY routines, in one operator act.

A new rule binds nobody: which routines hold it is config, one `rules:` list per routine.yaml.
Reaching the fleet one card at a time costs an act per routine — 33 of them on this instance —
and a pile of cards is a shape nobody clicks through, so a rule the operator asked for reaches
no run at all. This is the per-routine write (`library.rules.apply_changes`) in a loop, behind
ONE preview and ONE confirmation.

ADDITIVE ONLY, deliberately, like `triggers_remove`: this door binds and never unbinds. A rules
list replaced wholesale drops by forgetting — a payload typed without a rule the routine already
holds silently unbinds it — and that hazard has no place in a route whose whole purpose is to
touch many routines at once. Unbinding stays where it is seen one routine at a time.

The operator keeps the click. `permissions/configdial` leaves `rules` out of what a routine may
patch for itself precisely because it reaches other routines' surfaces, and nothing here
changes that: the route answers a request HE makes on the Library tab.
"""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.library import rules as rules_mod
from rsched.runs import registry
from rsched.web.routines.authority import RulesBody, apply_rule_edit
from rsched.web.routines.live_signal import active_run_dir
from rsched.web.routines.lookup import catalog, server_of

router = APIRouter(tags=["library"])


class BindBody(BaseModel):
    """The routines to bind the rule to, and the preview the caller is confirming."""

    slugs: list[str] = []
    impact_digest: str | None = None


def _digest(slug: str, gaining: list[str]) -> str:
    """Fingerprint of WHAT THE PREVIEW SAID: the rule, and who would gain it. A fleet that
    moved between preview and bind yields another digest, so the confirmation is of the act the
    operator was actually shown.
    """
    payload = f"rule:{slug}:{sorted(gaining)}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _plan(known: dict[str, registry.RoutineInfo], slug: str, wanted: list[str]) -> dict:
    """What binding `slug` to `wanted` would do, with nothing written.

    Three groups, because they need three different things from the operator: `gaining` is the
    work, `already` is the no-op he should see is a no-op (a re-run of the same bind is empty,
    not an error), and `unknown` names a slug this instance has no routine for.

    Read from ONE catalog, which the bind leg then writes through: a plan made against a second
    reading could name a routine the write no longer finds.
    """
    gaining, already, unknown = [], [], []
    for name in dict.fromkeys(wanted):
        info = known.get(name)
        if info is None:
            unknown.append(name)
        elif slug in rules_mod.current_rules(info.cfg.dir):
            already.append(name)
        else:
            gaining.append(name)
    return {"rule": slug, "gaining": gaining, "already": already, "unknown": unknown,
            "digest": _digest(slug, gaining)}


def _known_rule(request: Request, slug: str) -> None:
    """404 for a rule the library does not hold — the same reading `apply_changes` would raise
    on, asked before anything is written rather than part-way through the fleet.
    """
    if rules_mod.unknown(server_of(request).rules_home, [slug]):
        raise HTTPException(404, f"no rule {slug!r} in the library")


@router.post("/library/rules/{slug}/bind/preview")
def preview_bind(request: Request, slug: str, body: BindBody) -> dict:
    """Who would gain this rule, who already holds it, and the digest that confirms the act.

    Writes nothing.
    """
    _known_rule(request, slug)
    return _plan(catalog(request), slug, body.slugs)


@router.post("/library/rules/{slug}/bind")
def bind_rule(request: Request, slug: str, body: BindBody) -> dict:
    """Bind one rule to many routines, in one act, through the per-routine write.

    Each routine is written by `apply_rule_edit`, so a routine bound here is bound exactly as
    one bound on its own page: the same config commit, and the same signal to a live run, whose
    prompt is immutable and which therefore hears of a new rule by its prose being appended.

    A routine whose write FAILS does not stop the others and is reported in `failed`: the
    alternative — unwinding the fleet because one routine.yaml is unreadable — would leave the
    operator with neither the bind nor a clear account of it. The response says exactly which
    routines now hold the rule.
    """
    _known_rule(request, slug)
    known: dict[str, registry.RoutineInfo] = catalog(request)
    plan = _plan(known, slug, body.slugs)
    if plan["unknown"]:
        raise HTTPException(404, "no routine " + ", ".join(repr(s) for s in plan["unknown"]))
    if plan["gaining"] and body.impact_digest != plan["digest"]:
        raise HTTPException(
            409, f"binding {slug!r} would reach {len(plan['gaining'])} routine(s): "
                 f"{', '.join(plan['gaining'])} — re-request the preview and bind with "
                 f"impact_digest={plan['digest']} to confirm")
    bound, live, failed = [], [], []
    for name in plan["gaining"]:
        info = known[name]
        try:
            result = apply_rule_edit(request, info.cfg.dir, RulesBody(add=[slug]),
                                     active_run_dir(info))
        except HTTPException as exc:
            failed.append({"slug": name, "detail": str(exc.detail)})
            continue
        if slug in result["added"]:
            bound.append(name)
        if result.get("live"):
            live.append(name)
    return {"rule": slug, "bound": bound, "already": plan["already"], "live": live,
            "failed": failed}
