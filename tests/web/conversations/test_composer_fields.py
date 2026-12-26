"""The new-conversation form and the server that reads it may be two builds apart: what this build
does not know is refused by name, and what the console sends is known.
"""

from __future__ import annotations

from rsched.web.conversations.create import ComposerForm


def test_a_field_this_build_does_not_know_is_refused_by_name(api_client):
    """Dropped without a word, what the operator set in the newer form would be lost."""
    client, _ = api_client
    r = client.post("/api/conversations", data={"text": "hello", "a_field_from_a_newer_build": "x"})
    assert r.status_code == 422 and "a_field_from_a_newer_build" in r.text


def test_every_field_the_console_sends_is_known():
    """What `static/views/conversations/new.js` and `new-settings.js` append."""
    sent = {"text", "playbook", "model", "models", "efforts", "workdir", "fs_read_roots",
            "fs_write_roots", "max_turns", "max_total_turns", "max_wall_clock_min",
            "max_total_tokens", "deliberation", "permissions", "rules", "connections", "files"}
    assert sent <= set(ComposerForm.model_fields)
