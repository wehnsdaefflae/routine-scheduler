"""Builders for a rule that carries `assists:` — the rule in a library, a hold on it, a write root
a run may use, one declared assist on its own, and the stand-in loop a moment is fired on."""

from __future__ import annotations

from types import SimpleNamespace

import yaml

from rsched.engine.assists.state import AssistState
from rsched.library import assists as lib

TS = "20260905-190000"


def assist_rule(server, slug: str, moment: str, predicate: str, line: str,
                assist_id: str = "m") -> None:
    """A library rule declaring one assist. The payload follows the MOMENT, because the two
    are coupled: a chosen action can only be reached by stopping it, and a moment with no
    action in hand has nothing to stop."""
    home = server.rules_home
    home.mkdir(parents=True, exist_ok=True)
    payload = lib.MOMENT_PAYLOADS[moment][0]
    (home / f"{slug}.md").write_text(
        f"---\ntags: [a, b, c]\nassists:\n  - id: {assist_id}\n    moment: {moment}\n"
        f"    predicate: {predicate}\n    payload: {payload}\n    line: {line}\n---\n"
        f"# rule: {slug} — s\nbody\n", encoding="utf-8")


def grant_write_root(routine_dir, path) -> None:
    """Grant the routine a write root. Without one the engine refuses the write on its own
    terms, and a test asserting the proceed path would prove nothing about the hold."""
    cfg = routine_dir / "routine.yaml"
    raw = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
    raw["fs_write_roots"] = [str(path)]
    cfg.write_text(yaml.safe_dump(raw), encoding="utf-8")


def hold_rule(routine_dir, slugs: list[str]) -> None:
    """Bind the library rules `slugs` to the routine."""
    path = routine_dir / "routine.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw["rules"] = slugs
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")


def declared(rule: str, predicate: str, line: str) -> lib.Assist:
    """One assist as `rule` declares it, at the moment its predicate answers at and with that
    moment's payload."""
    moment = lib.PREDICATE_MOMENTS[predicate]
    [got], problems = lib.normalize_assists(
        [{"id": "m", "moment": moment, "predicate": predicate, "line": line,
          "payload": lib.MOMENT_PAYLOADS[moment][0]}], rule=rule)
    assert problems == [], problems
    return got


def moment_loop(routine_dir, *assists: lib.Assist):
    """What firing one moment reads of a loop: the assists in force, the messages, and a
    transcript whose events are kept in `loop.events` as (type, payload)."""
    events: list[tuple[str, dict]] = []
    ctx = SimpleNamespace(
        routine=SimpleNamespace(dir=routine_dir, rules=[a.rule for a in assists]),
        transcript=SimpleNamespace(event=lambda kind, payload: events.append((kind, payload))),
        user_replies=0, turn=9, run_ts="20261030-140004", run_id="r1", phase=None, depth=0,
        job_dir=None)
    return SimpleNamespace(ctx=ctx, assists=AssistState(declared=list(assists)), messages=[],
                           events=events)


# The names these builders had; an importer still using one moves to the name on the right.
_rule = assist_rule
_write_root = grant_write_root
_hold_rule = hold_rule
