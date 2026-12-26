"""Builders for a rule that carries `assists:` — the rule in a library, a hold on it, and a
write root a run may use."""

from __future__ import annotations

import yaml

from rsched.library import assists as lib

TS = "20260905-190000"


def assist_rule(server, slug: str, moment: str, predicate: str, line: str) -> None:
    """A library rule declaring one assist. The payload follows the MOMENT, because the two
    are coupled: a chosen action can only be reached by stopping it, and a moment with no
    action in hand has nothing to stop."""
    home = server.rules_home
    home.mkdir(parents=True, exist_ok=True)
    payload = lib.MOMENT_PAYLOADS[moment][0]
    (home / f"{slug}.md").write_text(
        f"---\ntags: [a, b, c]\nassists:\n  - id: m\n    moment: {moment}\n"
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


# The names these builders had; an importer still using one moves to the name on the right.
_rule = assist_rule
_write_root = grant_write_root
_hold_rule = hold_rule
