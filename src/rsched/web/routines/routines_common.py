"""Shared routine-endpoint plumbing: catalog lookups, the locked git-commit, the ONE
routine.yaml write choreography (`write_routine_config`), the run-is-live guard and queue,
control.json signalling, and the permission-layer detail — imported by most routers, the
conversation ones included (it used to live inside api_routines, which every sibling then
reached into).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException, Request

from rsched.config import changelog
from rsched.core.ids import now_iso, parse_run_id
from rsched.core.paths import atomic_write_json, atomic_write_yaml, read_json, read_yaml
from rsched.daemon import active_map
from rsched.permissions.capabilities import CAPABILITY_ACTIONS, EMPTY_CAPABILITIES
from rsched.runs import registry


def request_shim(app):
    """What a background drain needs of a `Request`: `.app.state`. The endpoints the drains
    reuse (`api_routine_patch.apply_updates`, `api_settings.apply_settings`) reach no further
    than `_state(request).server`, `.scheduler` and the git-commit helper, so a drain hands
    them the app itself rather than faking an HTTP request — a fake with more surface than the
    callee uses is a fake that drifts. One definition, because two identical ones drift apart.

    The return is deliberately UNANNOTATED: both callees are typed `Request`, which this is
    not, so annotating it `SimpleNamespace` makes every call site an arg-type error. The shim's
    whole premise is that the callees touch only `.app.state`.
    """
    return SimpleNamespace(app=app)


#: The only inbox filenames a web write endpoint may address. `answer-*` files belong to the
#: Decisions page and a path segment belongs to nobody: this pattern, not any caller, is what
#: keeps both out of a message PUT or DELETE.
_MSG_ID_RE = re.compile(r"^msg-[\w.+-]+$")


def merge_control(run_dir: Path, updates: dict) -> None:
    """Merge `updates` into the run's web-owned control.json (read-modify-write, atomic).
    ONE writer path for every mid-run signal — pause, switch_model, set_deliberation,
    add_rules / drop_rules — so no endpoint can drop a sibling's pending signal.
    """
    from rsched.core.paths import file_lock

    with file_lock(run_dir / ".control.lock") as acquired:
        if not acquired:
            raise HTTPException(409, "run controls are busy — retry this change")
        ctrl = read_json(run_dir / "control.json")
        ctrl = dict(ctrl) if isinstance(ctrl, dict) else {}
        ctrl.update(updates)
        atomic_write_json(run_dir / "control.json", ctrl)


def queued_message(inbox: Path, msg_id: str, *, via: str = "",
                   noun: str = "message") -> tuple[Path, dict]:
    """Resolve a message id to its still-queued inbox file, or 404.

    ONE implementation for every endpoint that rewrites or withdraws a queued inbox file —
    the routine Messages page and the audit feedback editor address the SAME directory, so a
    second copy of the id pattern is a guard that gets hardened on one endpoint and left
    alone on the other. `via` narrows resolution to the messages one channel wrote: the audit
    editor passes "web-audit" so it can only ever re-format its own tagged feedback, never a
    routine-page injection or a question answer. That keyword is stated at the audit call
    site and must stay there — the default here is NO filter, so dropping it silently widens
    the feedback editor to every queued file in the inbox. `noun` names the thing in
    both 404s.
    """
    if not _MSG_ID_RE.fullmatch(msg_id):
        raise HTTPException(404, f"malformed {noun} id {msg_id!r}")
    path = inbox / f"{msg_id}.json"
    obj = read_json(path)
    if not (isinstance(obj, dict) and (not via or obj.get("via") == via)):
        raise HTTPException(404,
                            f"this {noun} is no longer queued — a run already consumed it")
    return path, obj


def rewrite_queued_message(inbox: Path, msg_id: str, edit: Callable[[dict], dict], *,
                           via: str = "", noun: str = "message") -> dict:
    """Rewrite a still-queued inbox message in place through `messages.inbox.rewrite_message`
    — resolved by `queued_message` (same id pattern, same `via` narrowing), 404 once a drain
    has taken it. Never `atomic_write_json` on the resolved path: that re-creates a message
    a run consumed after the resolve, and delivers the edit twice.
    """
    from rsched.messages import inbox as inbox_mod

    path, _ = queued_message(inbox, msg_id, via=via, noun=noun)
    try:
        return inbox_mod.rewrite_message(path, edit)
    except LookupError:
        raise HTTPException(
            404, f"this {noun} is no longer queued — a run already consumed it") from None


def _state(request: Request):
    return request.app.state


def _catalog(request: Request) -> dict[str, registry.RoutineInfo]:
    return registry.scan(_state(request).server)


def _info(request: Request, slug: str) -> registry.RoutineInfo:
    """One routine, read directly — `registry.info`, not a catalog walk. Every
    `/routines/{slug}/*` handler starts here, and scanning ~35 directories to answer about
    one of them is the cost that made the per-routine surface expensive on a busy instance.
    """
    server = _state(request).server
    info = registry.info(server, server.routines_home, slug)
    if info is None:
        raise HTTPException(404, f"no routine {slug!r}")
    return info


def run_is_active(request: Request, info: registry.RoutineInfo) -> bool:
    """Is a run of THIS routine (or conversation) live in the runner right now?

    D247: the runner's active map is keyed by (home, slug), so the home has to be named. It is
    read off the dir — the same rule everything else tells a conversation from a routine by
    (`daemon.active_map.home_of`) — because this helper serves both worlds.
    """
    state = request.app.state
    return state.runner.is_active(active_map.home_of(state.server, info.cfg.dir), info.slug)


def guard_not_active(request: Request, info: registry.RoutineInfo,
                     noun: str = "routine") -> None:
    """409 while a run is active — the web layer edits config/files only between runs
    (shared with conversations, where the 'run' is a live reply).
    """
    if info.active_run or run_is_active(request, info):
        raise HTTPException(409, f"{noun} {info.slug!r} is busy (a run is active) "
                                 "— try again after it ends")


def queue_or_apply(request: Request, info: registry.RoutineInfo, kind: str,
                   payload: dict, apply_now) -> dict:
    """D78-A: a non-destructive routine edit made while a run is active is HELD in the
    durable pending-edit spool and replayed at run end (daemon reap), instead of being
    bounced with a 409 'busy' toast (F279). When no run is active, `apply_now()` runs
    immediately and its result is returned verbatim.

    `kind`/`payload` are the pending_edits record shape (`payload` must be JSON-round-trip
    plain data — it is written to disk and replayed by the daemon, which never sees the
    request). `apply_now` is a zero-arg callable doing the live edit (the same effect the
    applier will have at replay). Returns either that result, or `{ok, queued:true, …}`.
    """
    from rsched.settings import pending_edits

    if not (info.active_run or run_is_active(request, info)):
        return apply_now()
    home = request.app.state.server.routines_home
    if pending_edits.pending_count(home, info.slug) >= pending_edits.MAX_PENDING_EDITS:
        raise HTTPException(429, f"{info.slug!r} already has "
                                 f"{pending_edits.MAX_PENDING_EDITS} edits queued for run "
                                 "end — wait for the active run to finish")
    pending_edits.queue(home, info.slug, kind, payload)
    return {"ok": True, "queued": True,
            "pending": pending_edits.pending_count(home, info.slug),
            "detail": "a run is active — this edit is queued and applied when the run ends"}


def permission_layers_detail(server, cfg, *,
                             routine_only: list[str] | None = None) -> tuple[list[dict], dict]:
    """The two permission layers of a detail payload (shared with conversations): every
    library conduct doc as a toggle row (held ones active; `routine_only` marks the docs a
    conversation greys out), plus the machine-enforced capabilities mapping + its vocabulary.
    """
    from rsched.library import library_reads

    all_perms = library_reads.docs(server.permissions_home)
    held = set(cfg.permissions)
    permissions = [{"slug": p["slug"], "summary": p["summary"], "effect": p["effect"],
                    "title": p["title"],
                    "requires": p["requires"], "active": p["slug"] in held,
                    **({"routine_only": p["slug"] in routine_only}
                       if routine_only is not None else {})}
                   for p in all_perms]
    own_caps = cfg.capabilities or {}
    reservable = sorted({u for p in all_perms for u in (p["requires"].get("utils") or [])}
                        | set(own_caps.get("utils") or []))
    capabilities = {"active": {**EMPTY_CAPABILITIES, **own_caps},
                    "vocabulary": {"actions": list(CAPABILITY_ACTIONS), "utils": reservable}}
    return permissions, capabilities


#: What a web-side edit writes: the routine's config and its recipe tuning, nothing else.
CONFIG_FILES = ("routine.yaml", "tuning.yaml")


def _git_commit(request: Request, routine_dir: Path, message: str) -> None:
    """Commit a web-side config edit — `CONFIG_FILES` only — under the SAME per-repo lock the
    engine's autocommit takes (libgit), since a rule change is allowed during a LIVE run. The
    run's own files are its autocommit's: swept in here they would ride a config message and
    pass the autocommit's size ceiling. A commit that does not land is filed in the
    instance's health stream (`libgit.commit`).
    """
    paths = [name for name in CONFIG_FILES if (routine_dir / name).exists()]
    if not (routine_dir / ".git").exists() or not paths:
        return
    from rsched.git.libgit import commit
    commit(routine_dir, message, routines_home=_state(request).server.routines_home,
           paths=paths, only=True)


def write_routine_config(request: Request, info: registry.RoutineInfo, raw: dict, *,
                         message: str, fields: list[str],
                         values: dict | None = None) -> bool:
    """Land one edit of a routine's `routine.yaml` — the ONE choreography every web writer
    of that file performs, and the reason it is one function: the four steps are not
    optional and each site used to pick its own subset.

    Atomic write, commit under the per-repo lock, `scheduler.rescan()` so the fire table and
    the member-suppression set see the change now rather than at the next periodic pass, and
    (F337) `signal_config_change` so a run already in flight is TOLD what changed and which
    half of it reaches it. Returns whether a live run was told, which the caller reports as
    `told_live_run`.

    Before this, a permissions save committed and did neither of the last two — so unticking
    a conduct doc mid-run finished under the old docs in silence, on a page where every other
    save says `told_live_run`. `fields` is the applied-field list (R102). `values` carries
    what the LIVE-classified half of those fields now holds (`configflow.CLASSIFICATION`); it
    defaults to nothing to send, which is correct for a purely NEXT_RUN edit.
    """
    # F1020: the BEFORE mapping has to be read while it is still the before — the write below
    # is atomic, so there is no second chance. The record is appended after the write lands and
    # can never refuse one (config/changelog.py's docstring says why it is a record and not a gate).
    path = info.cfg.dir / "routine.yaml"
    before = read_yaml(path, {})
    atomic_write_yaml(path, raw)
    _git_commit(request, info.cfg.dir, message)
    changelog.record(_state(request).server.routines_home, info.slug, fields=fields,
                     before=before, after=raw, via=message, message=message)
    _state(request).scheduler.rescan()
    return signal_config_change(info, fields, values or {})


def active_run_dir(info: registry.RoutineInfo) -> Path | None:
    """The live run's directory, or None when nothing is running — so a rule change can
    reach a run already in flight. Shared by both homes (a conversation's reply is a run
    like any other).
    """
    if not info.active_run:
        return None
    try:
        _, ts = parse_run_id(info.active_run.run_id)
    except ValueError:
        return None
    d = info.cfg.dir / "runs" / ts
    return d if d.is_dir() else None


def signal_config_change(info, fields: list[str], values: dict) -> bool:
    """Tell a LIVE run that its config just changed (F337). No-op when nothing is running.

    The delivery seam is the one that already exists for reaching a running run — a signal in
    control.json, applied at the next turn boundary by `engine/switches.apply_config_change`,
    which adopts the live-classified fields and appends an ENGINE NOTE naming every changed
    field and which half it is in. Never a second invisible mutation path: whatever happens,
    the run is TOLD, which is what F337 records as missing.
    """
    run_dir = active_run_dir(info)
    if run_dir is None or not fields:
        return False
    merge_control(run_dir, {"config_change": {"fields": list(fields),
                                              "values": {k: v for k, v in values.items()
                                                         if k in fields},
                                              "ts": now_iso()}})
    return True
