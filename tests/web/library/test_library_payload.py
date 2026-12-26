"""`GET /api/library`: what the pickers start from, and a verdict for every kind the linter walks. A
kind the payload left out would read as clean to everyone who asks it.
"""

from __future__ import annotations

import yaml

from rsched.config import DEFAULT_PERMISSIONS, DEFAULT_RULES


def _pattern(slug: str, budgets: dict) -> tuple[str, str]:
    return f"patterns/{slug}.yaml", yaml.safe_dump(
        {"title": slug, "summary": "a settings pattern", "workflow": "general-task",
         "settings": {"budgets": budgets}})


def _served(client, *docs: tuple[str, str]) -> dict:
    for path, text in docs:
        target = client.app.state.server.libraries_home / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return client.get("/api/library").json()


def test_the_payload_carries_the_defaults_and_lists_rules_and_permissions_apart(api_client):
    """The pickers check their defaults from here, not from a list of their own."""
    client, _ = api_client
    body = _served(client, ("rules/a-rule.md", "# rule: a-rule — r\n\nbody\n"), (
        "permissions/a-permission.md",
        "---\nrequires: {}\n---\n# permission: a-permission — p\n\nbody\n"))
    assert body["default_rules"] == list(DEFAULT_RULES)
    assert body["default_permissions"] == list(DEFAULT_PERMISSIONS)
    assert [doc["slug"] for doc in body["rules"]] == ["a-rule"]
    assert [doc["slug"] for doc in body["permissions"]] == ["a-permission"]


def test_a_patterns_verdict_is_its_own(api_client):
    """Compared on the budgets alone: this library holds no workflow for a pattern to name."""
    client, _ = api_client
    rows = {row["slug"]: row["problems"] for row in _served(
        client, _pattern("stale", {"max_turns": 30, "max_subruns": 0}),
        _pattern("sound", {"max_turns": 30}))["patterns"]}
    assert any("max_subruns" in problem for problem in rows["stale"])
    assert not [problem for problem in rows["sound"] if "budget" in problem]


def test_a_global_reminder_that_does_not_lint_says_so(api_client):
    """The Library page is the only surface that can remove one."""
    client, _ = api_client
    body = _served(client, ("reminders/rem-mute.json",
                            '{"id": "rem-mute", "regex": "^util:", "description": ""}'))
    assert {row["id"]: bool(row["problems"]) for row in body["reminders"]} == {"rem-mute": True}
