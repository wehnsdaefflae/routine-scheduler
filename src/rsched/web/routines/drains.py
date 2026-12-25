"""The config edits that land with no request in hand, each by its own background loop: a patch a
routine's own `config_confirm` dial permits (queued by the run, `settings/autoapply.py`) and a
settings accept that waited for a run to end (`held_accepts`).

Both go through the writer a request goes through, `patch.apply_updates` and `settings.accept`: a
second writer would be a second way past its checks. One daemon process runs each loop, so each
spool has one consumer, and a queued edit is never lost silently: it applies, or a person sees why
it did not.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, HTTPException

from rsched.core.ids import now_iso
from rsched.messages import questions
from rsched.permissions import configdial
from rsched.runs import registry
from rsched.settings import autoapply, fields, pending_accepts

from . import held_accepts
from .busy import run_is_active
from .patch import apply_updates
from .settings import ApplyBody, accept

_apply_log = logging.getLogger("rsched.settings.autoapply")
_held_log = logging.getLogger("rsched.web.held_accepts")

#: How often each spool is looked at. Nobody waits on an auto-apply, which reaches the routine at
#: its next run; a held accept is a person waiting on a click.
AUTO_APPLY_INTERVAL_S = 60
HELD_ACCEPT_INTERVAL_S = 20


# -- the loops ----------------------------------------------------------------------------------


async def maintain_auto_applies(app: FastAPI) -> None:
    await _maintain(app, drain_auto_applies, AUTO_APPLY_INTERVAL_S, _apply_log, "auto-apply")


async def maintain_held_accepts(app: FastAPI) -> None:
    await _maintain(app, drain_held_accepts, HELD_ACCEPT_INTERVAL_S, _held_log, "held-accept")


async def _maintain(app: FastAPI, drain: Callable[[FastAPI], list[dict]], interval_s: float,
                    log: logging.Logger, what: str) -> None:
    """Drain in a thread, again and again, until cancelled. A pass that raises is logged and the
    loop goes on: ended, it would leave every later edit queued for good.
    """
    while True:
        try:
            await asyncio.to_thread(drain, app)
        except Exception as exc:
            log.warning("%s drain pass failed: %s", what, exc)
        await asyncio.sleep(interval_s)


# -- autonomous applies -------------------------------------------------------------------------


def drain_auto_applies(app: FastAPI) -> list[dict]:
    """Every queued request of every routine, oldest first within each; one row per request."""
    home = app.state.server.routines_home
    return [_auto_apply(app, slug, path)
            for slug in autoapply.slugs_with_pending(home)
            for path in autoapply.pending(home, slug)]


def _auto_apply(app: FastAPI, slug: str, request: Path) -> dict:
    """Apply one request, or file the decision card the run would have asked with; then drop it.
    Never raises, so one bad request does not hold up the rest.
    """
    server = app.state.server
    rec = autoapply.read_request(request)
    patch = dict(rec.get("patch") or {})
    try:
        info = registry.info(server, server.routines_home, slug)
        if info is None:
            raise LookupError(f"no routine {slug!r}")
        # The CURRENT dial: one turned down since the ask must stop the apply. The check when the
        # run asked only tells it early; this one makes it true.
        level = configdial.level_of(info.cfg.capabilities)
        if refusals := configdial.refusals(patch, level):
            _file_card(app, slug, rec, refusals[0])
            row = {"slug": slug, "ok": False, "refused": refusals[0]}
        else:
            result = apply_updates(
                app, info, dict(patch),
                message=f"routine.yaml autonomous apply ({', '.join(sorted(patch))}) "
                        f"— config_confirm: {level}")
            updated = result.get("updated") or []
            row = {"slug": slug, "ok": True, "updated": updated}
            _apply_log.info("auto-apply for %s: %s", slug, ", ".join(updated))
    except Exception as exc:
        _apply_log.warning("auto-apply for %s failed: %s", slug, exc)
        try:
            _file_card(app, slug, rec, f"the apply failed: {exc}")
        except Exception as inner:
            _apply_log.warning("auto-apply fallback card for %s failed: %s", slug, inner)
        row = {"slug": slug, "ok": False, "error": str(exc)}
    request.unlink(missing_ok=True)
    return row


def _file_card(app: FastAPI, slug: str, rec: dict, why: str) -> None:
    """File the request as an ordinary decision under its own `qid`, saying why it is one."""
    question = str(rec.get("question") or "").strip() or "a config change this run proposed"
    questions.file_question(
        app.state.server.routines_home / slug, str(rec.get("qid") or f"aa-{now_iso()}"),
        f"{question}\n\n[the autonomous apply was refused: {why}]",
        [], str(rec.get("ts") or now_iso()),
        qtype="question", config_patch=dict(rec.get("patch") or {}))


# -- held accepts -------------------------------------------------------------------------------


def drain_held_accepts(app: FastAPI) -> list[dict]:
    """Every routine's held accept whose run has ended; one row per accept that was settled."""
    return [row for slug in pending_accepts.slugs_held(app.state.server.routines_home)
            if (row := replay_held_accept(app, slug)) is not None]


def replay_held_accept(app: FastAPI, slug: str) -> dict | None:
    """Apply or expire the accept held for one routine; None when there is none to settle yet.

    It EXPIRES whole when a field it changes has moved since the click: somebody decided that field
    later, and applying the rest would land the half-applied state the refusal exists to prevent.
    An expired record stays on the page, naming what moved, until the next accept replaces it.
    """
    server = app.state.server
    home = server.routines_home
    rec = pending_accepts.read(home, slug)
    if rec is None or rec.get("expired") is not None or rec.get("error"):
        return None
    info = registry.info(server, home, slug)
    if info is None:
        pending_accepts.clear(home, slug)
        _held_log.warning("held accept dropped: no routine %r", slug)
        return {"slug": slug, "ok": False, "error": f"no routine {slug!r}"}
    changes, pattern = dict(rec.get("changes") or {}), rec.get("pattern")
    if run_is_active(app, info):
        # A run that started since makes the stored expected end another run's: hold it anew.
        if info.active_run is not None and info.active_run.run_id != rec.get("run_id"):
            held_accepts.hold(server, info, changes=changes, pattern=pattern,
                              base=dict(rec.get("base") or {}))
        return None
    if stale := pending_accepts.stale_keys(rec, fields.snapshot(info.cfg)):
        pending_accepts.expire(home, slug, stale)
        _held_log.info("held accept for %s expired: %s moved under it", slug, ", ".join(stale))
        return {"slug": slug, "ok": False, "expired": stale}
    try:
        result = accept(app, slug, ApplyBody(changes=changes, pattern=pattern))
    except (HTTPException, OSError, ValueError) as exc:
        detail = str(getattr(exc, "detail", None) or exc)
        pending_accepts.expire(home, slug, [], error=detail)
        _held_log.warning("held accept for %s could not be applied: %s", slug, detail)
        return {"slug": slug, "ok": False, "error": detail}
    pending_accepts.clear(home, slug)
    applied = result.get("applied") or []
    _held_log.info("held accept for %s applied at run end: %s", slug,
                   ", ".join(applied) or "nothing")
    return {"slug": slug, "ok": True, "applied": applied}
