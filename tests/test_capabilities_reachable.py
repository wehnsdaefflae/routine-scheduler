"""A held permission's conduct prose is offered only when some kind usable this run can
exercise it: a narrow revise leg (engine/finish/reviseleg.py) holds six kinds, so teaching it how to
run ad-hoc host commands or author a util names capabilities the engine will refuse, while the
recipe-authoring note it needs — whose `write_recipe` gates the recipe PATH rather than a kind —
has to survive the same filter."""

from __future__ import annotations

from pathlib import Path

from helpers import run_context, server_for
from rsched.engine.prompt.capabilities import capabilities_digest
from rsched.permissions.grantpolicy import GrantPolicy

DOCS = {
    "shell": ("actions: [shell]", "run ad-hoc host commands"),
    "util-authoring": ("actions: [write_util, revise_util]", "create and revise the shared utils"),
    "recipe-authoring": ("actions: [write_recipe]", "revise this routine's own instructions"),
    "messaging-zulip": ("utils: [zulip:send]", "post to Zulip"),
}


def _library(home: Path) -> None:
    perms = home / "permissions"
    perms.mkdir(parents=True, exist_ok=True)
    for slug, (requires, summary) in DOCS.items():
        (perms / f"{slug}.md").write_text(
            f"---\neffect:\n  with: does the thing\n  without: does not\n  when: needed\n"
            f"tags: [a, b, c]\nrequires:\n  {requires}\n---\n"
            f"# permission: {slug} — {summary}\n\nConduct for {slug}.\n", encoding="utf-8")


def _digest(routine_dir: Path, kinds: set[str], active: tuple[str, ...]) -> str:
    server = server_for(routine_dir)
    _library(server.libraries_home)
    ctx = run_context(routine_dir, "20261216-010000", server=server)
    ctx.grants = GrantPolicy(actions=frozenset(kinds), active=active)
    return capabilities_digest(ctx, set(kinds))


def test_a_narrow_leg_is_not_taught_the_kinds_it_cannot_emit(make_routine):
    """The six kinds a revise leg holds cannot reach `shell` or `write_util`, so neither
    permission is named and neither conduct body is rendered."""
    leg = {"read_file", "write_file", "edit_file", "list_models", "report", "finish"}
    text = _digest(make_routine(slug="legged"), leg,
                   ("shell", "util-authoring", "recipe-authoring"))
    assert "permission: shell" not in text
    assert "util-authoring" not in text
    assert "Held permissions (conduct notes below): recipe-authoring." in text


def test_a_full_run_keeps_every_permission_it_holds(make_routine):
    """The filter is about reach, not about dropping prose: a run holding the kinds keeps the
    notes it has always been given."""
    full = {"shell", "util", "write_util", "read_file", "edit_file", "finish"}
    text = _digest(make_routine(slug="whole"), full, ("shell", "util-authoring"))
    assert "permission: shell" in text
    assert "Held permissions (conduct notes below): shell, util-authoring." in text


def test_a_util_only_permission_needs_the_util_kind(make_routine):
    """A permission whose `requires:` names only utils is reachable through the `util` kind
    alone, so a leg without it is not taught that conduct."""
    leg = {"read_file", "edit_file", "finish"}
    assert "messaging-zulip" not in _digest(make_routine(slug="noutil"), leg,
                                            ("messaging-zulip",))
    assert "messaging-zulip" in _digest(make_routine(slug="withutil"), leg | {"util"},
                                        ("messaging-zulip",))
