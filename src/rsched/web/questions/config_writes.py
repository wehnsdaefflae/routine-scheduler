"""The two answers that change the asking routine's `routine.yaml`: a FOREVER decision on an
access request, and a root command warning answered "… from now on".

The person's click is the one sanctioned config write — the engine never writes this file, it
only applies the same choice to the live run that reads the answer. Each function returns the
fields the answer file must carry.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException, Request

from rsched.config import changelog
from rsched.core.paths import atomic_write_yaml, read_yaml
from rsched.engine.asks.grantoverlay import DECISION_PHRASES, DECISIONS
from rsched.permissions import entities, grants_apply, rootmodes
from rsched.runs import registry
from rsched.settings.configflow import ADOPTABLE
from rsched.web.routines.config_write import commit_config
from rsched.web.routines.live_signal import signal_config_change


def decide_access(request: Request, match: dict, routine_dir: Path, decision: str) -> dict:
    """Settle an ACCESS REQUEST with one typed decision: persist a forever-decision now, and
    resolve a one-run connection grant's account. The answer's `text` becomes the decision's
    phrase, so every surface that renders the answer reads one vocabulary.
    """
    if decision not in DECISIONS:
        raise HTTPException(400, f"unknown decision {decision!r} — expected one of "
                                 f"{', '.join(DECISIONS)}")
    ids = [str(r) for r in match.get("request") or []]
    if not ids:
        raise HTTPException(400, "this question is not an access request — answer it "
                                 "with text")
    fields: dict = {"decision": decision, "text": DECISION_PHRASES[decision],
                    "intermediate": False}
    if decision.endswith("_forever"):
        fields.update(_persist_grant(request, routine_dir, ids, decision))
    elif decision == "allow_now":
        for eid in ids:
            if eid.startswith("connection:"):
                fields["account"] = grants_apply.resolve_account(eid.partition(":")[2])
    elif decision == "allow_once":
        _require_once_grantable(ids)
    return fields


def save_root_check(request: Request, match: dict, routine_dir: Path, text: str) -> dict:
    """Write the root-command mode a "from now on" option names; {} for any other answer."""
    switch = rootmodes.parse(text) if match.get("type") == rootmodes.QTYPE else None
    if switch is None or switch[1] != "general":
        return {}
    path = routine_dir / "routine.yaml"
    before = read_yaml(path, {})
    if not isinstance(before, dict):
        return {}
    mode = switch[0]
    after = {**before, "root_check": mode}
    message = f"root command check set to {mode} at a warning"
    atomic_write_yaml(path, after)
    commit_config(request.app.state.server, routine_dir, message)
    changelog.record(routine_dir.parent, routine_dir.name, fields=["root_check"],
                     before=before, after=after, via="root command warning", message=message)
    # the asker reads the mode off the answer; a later run may be the live one by now
    _tell_live_run(request, routine_dir, before)
    return {"root_check_saved": mode}


def _persist_grant(request: Request, routine_dir: Path, ids: list[str], decision: str) -> dict:
    server = request.app.state.server
    before = read_yaml(routine_dir / "routine.yaml", {})
    fields = grants_apply.apply_forever(server, routine_dir, ids, decision)
    commit_config(server, routine_dir, f"grant decision via web ({decision}: {', '.join(ids)})")
    request.app.state.scheduler.rescan()
    _tell_live_run(request, routine_dir, before)
    return fields


def _require_once_grantable(ids: list[str]) -> None:
    """Refuse `allow_once` for an entity whose single use the engine cannot recognise."""
    bad = [eid for eid in ids
           if (parsed := entities.parse_entity(eid)) is None
           or parsed[0] not in entities.ONCE_CLASSES]
    if bad:
        raise HTTPException(
            400, f"allow_once applies only to once-grantable classes "
                 f"({', '.join(sorted(entities.ONCE_CLASSES))}:*) — not to "
                 f"{', '.join(bad)}; use allow now / allow forever for those")


def _tell_live_run(request: Request, routine_dir: Path, before: object) -> None:
    """Signal a live run every key the answer moved. What was decided reaches the asking run
    through the answer itself; this names the whole edit — a `grants:` row or the root check
    adopted live, a capability cascade that waits for the next run.
    """
    prev = before if isinstance(before, dict) else {}
    after = read_yaml(routine_dir / "routine.yaml", {})
    after = after if isinstance(after, dict) else {}
    fields = sorted(k for k in {*prev, *after} if prev.get(k) != after.get(k))
    info = registry.info(request.app.state.server, routine_dir.parent, routine_dir.name)
    if info is not None and fields:
        signal_config_change(info, fields, {k: after.get(k) for k in fields if k in ADOPTABLE})
