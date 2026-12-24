"""`PATCH /routines/{slug}` — the one validated writer of a routine's config.

Split out of `api_routine_edit.py` (F393). A routine never writes its own `routine.yaml`, so
this is the single path config changes take, and it carries the whole burden of that: per-field
validation, `extra="forbid"` so a misspelled key is a 422 rather than a silent drop, an
`updated` list the Decisions page verifies its patch against, and (F337) the signal that tells a
LIVE run what changed and which half of it reaches it now.

The request model itself is `settings/patchmodels.RoutinePatch`, beside the typed `schedule`
patch it carries: the filing checks below the web layer judge a proposal with the same model.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from rsched.config import timezone
from rsched.config.base import TUNING_KEYS
from rsched.core.paths import read_yaml
from rsched.library import rules as rules_mod
from rsched.settings.config_fields import (
    clean_tags,
    friendly_cron,
    validate_keep_runs,
    validate_roots,
    validate_shared_reminders,
)
from rsched.settings.patch_merge import (
    apply_bindings,
    apply_ladder,
    apply_run_gate,
    apply_tuning,
    validate_tuning,
    without_triggers,
)
from rsched.settings.patchmodels import RoutinePatch

from .routines_common import (
    _git_commit,
    _info,
    _state,
    signal_config_change,
    write_routine_config,
)

router = APIRouter(tags=["routine-patch"])

#: The RECIPE-classed keys a settings patch may carry — they land in `tuning.yaml`, never in
#: `routine.yaml`. Taken from the ENGINE's own vocabulary rather than restated: a knob added to
#: `config.base.TUNING_KEYS` and given a control must not need a second edit here to be saved,
#: and one removed there must stop being accepted here.
TUNING_FIELDS = TUNING_KEYS
#: Every tuning key must be DECLARED on RoutinePatch, or it is dropped by pydantic before
#: `apply_updates` ever sees it — a control that saves nothing while the page reports success.
#: Checked at import, because the two halves live in different files and the failure is silent:
#: this is also the static reference to those fields, which are otherwise read only through the
#: generic loop below.
assert not set(TUNING_FIELDS) - set(RoutinePatch.model_fields), (  # noqa: S101
    f"tuning keys missing from RoutinePatch: "
    f"{sorted(set(TUNING_FIELDS) - set(RoutinePatch.model_fields))}")


def _apply_pattern_fields(server, raw: dict, updates: dict) -> None:
    """`pattern` names the library settings pattern this routine follows — a REFERENCE: the
    routine's values stay its own, the pattern is what the page reads them against. An unknown
    slug is a 400; `""` follows none and removes the key, so "no pattern" has one spelling.
    `shared_reminders` are the library's shared reminders it reads, each an id the store holds.
    Pops both keys.
    """
    from rsched.library import patterns

    if "pattern" in updates:
        want = (updates.pop("pattern") or "").strip()
        if not want:
            raw.pop("pattern", None)
        elif patterns.document(server.libraries_home, want) is None:
            raise HTTPException(400, f"no settings pattern {want!r} in the library")
        else:
            raw["pattern"] = want
    if "shared_reminders" in updates:
        want_ids = [str(r) for r in updates.pop("shared_reminders") or []]
        validate_shared_reminders(server, want_ids)
        if want_ids:
            raw["shared_reminders"] = sorted(set(want_ids))
        else:
            raw.pop("shared_reminders", None)


def _apply_rules_field(rules_home: Path, routine_dir: Path, raw: dict, updates: dict) -> None:
    """Bind/unbind the routine's general rules from a PATCH `rules` list — REPLACE wholesale,
    validated against the library through the ONE canonical path (rules.apply_changes), so a
    config_patch carrying `rules` (a Decisions-page `approve & apply` for a rule-binding
    decision) applies here — before F392 the key hit RoutinePatch's extra=forbid and 422'd
    invisibly. Pops `rules`;
    an unknown slug is a legible 400. Next-run semantics like every other field here.
    """
    if "rules" not in updates:
        return
    want = updates.pop("rules") or []
    if not isinstance(want, list) or any(not isinstance(r, str) for r in want):
        raise HTTPException(400, "rules: must be a list of rule slugs")
    held = rules_mod.current_rules(routine_dir)
    add = [r for r in want if r not in held]
    remove = [r for r in held if r not in want]
    try:
        rules_mod.apply_changes(rules_home, routine_dir, add, remove)
    except KeyError as exc:
        raise HTTPException(400, f"unknown rule: {exc.args[0]!r}") from exc
    raw["rules"] = rules_mod.current_rules(routine_dir)

def _apply_permissions_fields(request: Request, info, raw: dict, updates: dict) -> None:
    """Apply a PATCH's `permissions` / `capabilities` through the ONE canonical path — the
    two-layer resolve a conversation's permissions editor uses too (D132/F482).

    A decision could propose every other part of a routine's config and not this one: the
    two authority keys were absent from `RoutinePatch`, so a config_patch carrying them hit
    `extra="forbid"` and 422'd — the operator was told to go and click the editor himself.
    The operator settled that on 2026-09-15: a config_patch MAY carry them, routed to the
    permissions surface, with the honesty gate kept.

    Routing, not merging, is the whole point. These two keys are the authority surface, and
    `write_permission_layers` is what makes them safe: unknown doc slugs are dropped, a junk
    capabilities mapping is a 422, and the mapping is RAISED to cover every held doc's requires
    and FLOORED back to them (D8). Letting these fall through to the generic top-level merge
    instead would write an unvalidated `permissions:` list and a capabilities mapping that
    could contradict it — authority granted by a key nobody cascaded. Sharing the writer with
    the editor is what makes that true of BOTH doors.

    REPLACE wholesale, exactly like the editor: `permissions` is the held-doc set, not an
    addition to it, because that is what the one canonical resolver means by `active`. A patch
    naming only `capabilities` keeps the routine's current docs; one naming only `permissions`
    re-floors the existing mapping against the new set. Pops both keys, so the caller's
    catch-all merge never sees them.
    """
    if "permissions" not in updates and "capabilities" not in updates:
        return
    from .api_routine_edit import PermissionsBody, write_permission_layers

    want_docs = updates.pop("permissions", None)
    want_caps = updates.pop("capabilities", None)
    if want_docs is None:
        want_docs = list(info.cfg.permissions or [])
    if not isinstance(want_docs, list) or any(not isinstance(p, str) for p in want_docs):
        raise HTTPException(400, "permissions: must be a list of permission-doc slugs")
    if want_caps is not None and not isinstance(want_caps, dict):
        raise HTTPException(400, "capabilities: must be a mapping")
    body = PermissionsBody(active=want_docs, capabilities=want_caps)
    write_permission_layers(_state(request).server, info, body, raw)


def _apply_resource_fields(raw: dict, updates: dict) -> None:
    """Place the routine.yaml resource fields a PATCH carries that the caller's generic
    top-level merge can't handle on its own: retention.keep_runs (nested under `retention:`),
    the fs roots (validated, stripped — left in `updates` for the wholesale merge), and the
    schedule (a friendly spec → cron + the server's tz). Pops what
    it consumes. A write root covering the routine's own dir unlocks recipe self-editing
    (permissions/grantpolicy.py) — the user's deliberate choice here, the same lever the
    routine-improver holds.

    `enabled` needs nothing here: the generic merge writes it where every reader looks. The
    friendly cadence is the other door to the same key — its "disabled" choice switches the
    routine off and any real cadence switches it back on — unless the patch names `enabled`
    itself, which the merge then writes over it.
    """
    if "keep_runs" in updates:
        n = updates.pop("keep_runs")
        validate_keep_runs(n)
        raw.setdefault("retention", {})["keep_runs"] = n
    for roots_key in ("fs_read_roots", "fs_write_roots"):
        if roots_key in updates:
            # absolute, deduplicated, and never a credential store (SEC-1) — the one
            # enforcer every grant edge calls (config_fields.validate_roots). `current` is
            # what the FILE holds for this key, which is how a guarded root can be NARROWED
            # (F582): the enforcer allows a value already there or strictly inside it, and
            # refuses a new one and a widening exactly as before.
            updates[roots_key] = validate_roots(roots_key, updates[roots_key],
                                                current=raw.get(roots_key))
    if "schedule" in updates:
        # typed by SchedulePatch: a raw cron and its tz arrive valid
        sched_patch = updates.pop("schedule") or {}
        raw.setdefault("schedule", {})
        if "friendly" in sched_patch:
            friendly = sched_patch.pop("friendly")
            cron = friendly_cron(friendly)
            raw["schedule"].update(cron=cron, tz=timezone.server_tz())
            raw["enabled"] = friendly.get("frequency") != "disabled"
        # merge the remaining RAW keys (cron / tz) — a friendly spec was already
        # translated and popped above; tz is preserved when only cron is sent.
        raw["schedule"].update(sched_patch)

@router.patch("/routines/{slug}")
def patch_routine(request: Request, slug: str, patch: RoutinePatch) -> dict:
    info = _info(request, slug)
    updates = patch.model_dump(exclude_none=True)
    if patch.run_gate is not None:
        updates["run_gate"] = patch.run_gate.model_dump(exclude_unset=True)
    # SENT as null: the one spelling of "clear it"
    if "outcome" in patch.model_fields_set and patch.outcome is None:
        updates["outcome"] = None
    return apply_updates(request, info, updates)


def apply_updates(request: Request, info, updates: dict, *, message: str = "") -> dict:
    """Apply already-validated PATCH fields to a routine's `routine.yaml` — the one writer the
    PATCH route and the settings page's single "accept changes" both go through, so a value
    lands the same way whichever door it came in by. `updates` has RoutinePatch's shape.

    ALL OR NOTHING: every field is judged before anything is written. Two of them write
    outside the one final save — the rule binder (`rules.apply_changes`) and the tuning file
    — and both used to write first, so a patch refused over a LATER field (an unknown pattern,
    a bad cron) had already rebound the routine's rules or re-levelled its deliberation:
    uncommitted, unscanned, unannounced to a live run, under a 4xx that said nothing landed.
    """
    # No busy-guard (D35): pure routine.yaml config, read at run START only — saving
    # mid-run applies at the next run. Destructive ops (archive) keep their guard.
    path = info.cfg.dir / "routine.yaml"
    raw = read_yaml(path, {})
    signal_values = dict(updates)
    # `updated` reports every field this PATCH applied. Captured BEFORE the appliers pop
    # what they consume (models/connections/machines/grants/keep_runs/schedule) — the
    # response and commit message must not under-report, because the Decisions page's
    # config-patch apply verifies its patch keys against this list (R102: a key an
    # endpoint silently ignores must read as NOT applied, never as success).
    requested = list(updates)
    # The TUNING keys are not config: they land in tuning.yaml (recipe-classed), never in
    # routine.yaml (the user's sealed authority surface). Judged FIRST, so a tuning-only patch
    # returns without rewriting routine.yaml; in a mixed patch they are written only once every
    # other field has passed — one set, never a special case per key.
    tuning = {k: updates.pop(k) for k in TUNING_FIELDS if updates.get(k) is not None}
    if tuning:
        validate_tuning(tuning)
        if not updates:
            # `apply_tuning` re-validates (cheap, and it is the shared entry point both
            # surfaces call) and applies the `oversight_turns: 0` → removal rule.
            fixed = apply_tuning(info.cfg.dir, tuning)
            _git_commit(request, info.cfg.dir,
                        f"tuning.yaml edit via web ({', '.join(tuning)})")
            _state(request).scheduler.rescan()
            live = signal_config_change(info, list(tuning), dict(tuning))
            return {"ok": True, "updated": list(tuning),
                    **({"told_live_run": True} if live else {}),
                    **({"repaired": fixed} if fixed else {})}
    apply_bindings(_state(request).server, raw, updates, slug=info.slug)
    # Validate the grant-decision rows (entities.py ids → bool); REPLACE wholesale —
    # removing a row returns that entity to undecided (asked on first use / requestable).
    if "grants" in updates:
        from rsched.permissions.entities import normalize_grants
        gmap, gproblems = normalize_grants(updates.pop("grants") or {})
        if gproblems:
            raise HTTPException(400, "; ".join(gproblems))
        raw["grants"] = gmap
    # D132/F482: the two authority keys route to the permissions surface's own resolver rather
    # than the generic merge below — a decision may now propose them, and what lands is what the
    # editor would have written.
    _apply_permissions_fields(request, info, raw, updates)
    _apply_pattern_fields(_state(request).server, raw, updates)
    # F759: each merger returns the stale keys it dropped from the block it WROTE — a key a
    # rename left in the stored file, which no patch could name (naming it is a 400) and every
    # save used to carry forward for `load_routine` to report again. Named in the response, so
    # a repair is learned from the observation rather than from a problem line that stopped.
    repaired: list[str] = []
    if "run_gate" in updates:
        repaired += apply_run_gate(raw, updates)
    _apply_resource_fields(raw, updates)
    if "ladder" in updates:
        repaired += apply_ladder(raw, updates)
    if "tags" in updates:
        raw["tags"] = clean_tags(updates.pop("tags"))
    if "triggers_remove" in updates:
        raw["triggers"] = without_triggers(raw.get("triggers"), updates.pop("triggers_remove"))
    # Rules bind/unbind through the ONE canonical path (rules.apply_changes, F392). LAST of the
    # appliers, because it writes: it refuses an unknown slug first, and nothing after refuses.
    _apply_rules_field(_state(request).server.rules_home, info.cfg.dir, raw, updates)
    for key, val in updates.items():
        if isinstance(val, dict) and isinstance(raw.get(key), dict):
            raw[key].update(val)
        else:
            raw[key] = val
    if tuning:
        # The MIXED patch's write (config keys passed, so routine.yaml was rewritten above).
        # Through the SAME shared helper as the tuning-only path: the `oversight_turns: 0` →
        # removal rule used to sit before both and would otherwise be lost on this one.
        repaired += apply_tuning(info.cfg.dir, tuning)
    # F337 rides in the shared writer: a run already in flight booted its policy, schema and
    # prompt from the OLD config, and is told what changed and which half reaches it now.
    live = write_routine_config(
        request, info, raw,
        message=message or f"routine.yaml edit via web ({', '.join(requested)})",
        fields=requested, values=signal_values)
    return {"ok": True, "updated": requested,
            **({"told_live_run": True} if live else {}),
            **({"repaired": repaired} if repaired else {})}
