"""What a conversation holds that nobody configured: the reminder layer and run history at the
ROUTINE's defaults, because a layer nobody switches on never learns anything."""

from __future__ import annotations

from rsched.config import DEFAULT_CAPABILITIES, load_routine
from rsched.runs import conversations as conv_mod
from servers import authed_client, seeded_server


def test_a_new_conversation_holds_the_defaults_its_composer_showed(tmp_path):
    """The composer previews what creating will write, so the two must agree."""
    server = seeded_server(tmp_path)
    cfg, problems = load_routine(
        conv_mod.create_conversation(server, slug="c-defaults", first_message="hello"))
    assert not problems
    with authed_client(server) as c:
        preview = c.get("/api/conversations/defaults").json()["capabilities"]["active"]
    for held in (cfg.capabilities, preview, DEFAULT_CAPABILITIES):
        assert (held["reminders"], held["runs"]) == ("local", "last")
