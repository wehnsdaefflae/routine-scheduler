"""A conversation's stored access decisions, one row at a time: the denials it carries and the
allow-forever grants it holds. Each clear is locked to one sign."""

from __future__ import annotations

import pytest
import yaml

from decision_builders import bare_conversation, conversation_server
from servers import authed_client


def _grants(conv) -> dict:
    """The rows the conversation's routine.yaml holds."""
    raw = yaml.safe_load((conv / "routine.yaml").read_text(encoding="utf-8")) or {}
    return raw.get("grants") or {}


@pytest.fixture
def conv(tmp_path):
    server = conversation_server(tmp_path)
    c_dir = bare_conversation(
        server.conversations_home,
        grants={"util:signal": False, "action:shell": False, "secret:NTFY_URL": True})
    with authed_client(server) as c:
        yield c, c_dir, c_dir.name


def test_the_declined_rows_are_listed_and_the_allow_rows_are_not(conv):
    """The denials are the FALSE rows; a true row is a grant and has its own reader."""
    c, _c_dir, slug = conv
    body = c.get(f"/api/conversations/{slug}/declined").json()
    assert body["slug"] == slug
    assert body["declined"] == ["action:shell", "util:signal"]


def test_clearing_a_row_returns_it_to_undecided_and_keeps_every_other_grant_row(conv):
    c, c_dir, slug = conv
    out = c.post(f"/api/conversations/{slug}/declined/clear", json={"entity": "util:signal"})
    assert out.status_code == 200, out.text
    assert out.json()["declined"] == ["action:shell"]
    # The other rows survive, which is why this is a clear-one and not a replace: the
    # allow-forever row a Decisions click writes into the same mapping would otherwise be
    # dropped by any save from a page that cannot re-read the file first.
    assert _grants(c_dir) == {"action:shell": False, "secret:NTFY_URL": True}


def test_the_tombstone_a_deny_forever_click_leaves_is_what_this_clears(tmp_path):
    """`grants_apply.apply_forever` is what a deny-forever click runs, so its row has to be one
    this route finds."""
    from rsched.permissions import grants_apply

    server = conversation_server(tmp_path)
    c_dir = bare_conversation(server.conversations_home)
    grants_apply.apply_forever(server, c_dir, ["util:discord"], "deny_forever")
    assert _grants(c_dir) == {"util:discord": False}
    with authed_client(server) as c:
        listed = c.get(f"/api/conversations/{c_dir.name}/declined").json()
        assert listed["declined"] == ["util:discord"]
        cleared = c.post(f"/api/conversations/{c_dir.name}/declined/clear",
                         json={"entity": "util:discord"})
        assert cleared.status_code == 200, cleared.text
    assert _grants(c_dir) == {}


def test_a_row_the_conversation_never_declined_is_404(conv):
    c, c_dir, slug = conv
    missing = c.post(f"/api/conversations/{slug}/declined/clear", json={"entity": "util:mail"})
    assert missing.status_code == 404
    # An ALLOW row is not a declined row either: this surface only ever loosens a denial, so it
    # must not become a way to delete a grant.
    assert c.post(f"/api/conversations/{slug}/declined/clear",
                  json={"entity": "secret:NTFY_URL"}).status_code == 404
    assert _grants(c_dir) == {"util:signal": False, "action:shell": False,
                              "secret:NTFY_URL": True}


def test_a_withheld_secret_is_listed_and_clearable(tmp_path):
    """A false `secret:` row is a denial too, and a conversation has no other surface that can
    clear it."""
    server = conversation_server(tmp_path)
    c_dir = bare_conversation(server.conversations_home,
                              grants={"secret:NTFY_URL": False, "util:signal": False})
    with authed_client(server) as c:
        slug = c_dir.name
        assert c.get(f"/api/conversations/{slug}/declined").json()["declined"] == [
            "secret:NTFY_URL", "util:signal"]
        out = c.post(f"/api/conversations/{slug}/declined/clear",
                     json={"entity": "secret:NTFY_URL"})
        assert out.status_code == 200, out.text
    assert _grants(c_dir) == {"util:signal": False}


def test_an_unknown_conversation_is_404_and_creates_nothing(tmp_path):
    """A mistyped slug must not materialize a config file for a conversation that does not exist."""
    server = conversation_server(tmp_path)
    bare_conversation(server.conversations_home)
    with authed_client(server) as c:
        assert c.get("/api/conversations/c-nope/declined").status_code == 404
        assert c.post("/api/conversations/c-nope/declined/clear",
                      json={"entity": "util:signal"}).status_code == 404
    assert not (server.conversations_home / "c-nope").exists()


def test_a_routine_slug_is_not_reachable_through_the_conversation_route(conv, make_routine):
    """The router resolves in the conversations home alone, so it cannot clear a ROUTINE's
    denial."""
    c, _c_dir, _slug = conv
    make_routine("grantr")
    assert c.get("/api/conversations/grantr/declined").status_code == 404
    assert c.post("/api/conversations/grantr/declined/clear",
                  json={"entity": "util:signal"}).status_code == 404


def test_the_held_rows_are_listed_and_the_declined_rows_are_not(conv):
    """What the conversation holds is the TRUE rows."""
    c, _c_dir, slug = conv
    body = c.get(f"/api/conversations/{slug}/grants").json()
    assert body["slug"] == slug
    assert body["held"] == ["secret:NTFY_URL"]


def test_withdrawing_a_held_grant_returns_it_to_undecided_and_keeps_every_other_row(conv):
    c, c_dir, slug = conv
    out = c.post(f"/api/conversations/{slug}/grants/clear", json={"entity": "secret:NTFY_URL"})
    assert out.status_code == 200, out.text
    assert out.json()["held"] == []
    assert out.json()["cleared"] == "secret:NTFY_URL"
    # One named row, never a wholesale replace: the tombstones in the same mapping survive, so a
    # withdrawal from this click-to-write panel cannot drop a deny row that landed in between.
    assert _grants(c_dir) == {"util:signal": False, "action:shell": False}


def test_the_row_an_allow_forever_click_leaves_is_what_this_withdraws(tmp_path):
    """`grants_apply.apply_forever` is what an allow-forever click runs, so its row has to be one
    this route finds."""
    from rsched.permissions import grants_apply

    server = conversation_server(tmp_path)
    c_dir = bare_conversation(server.conversations_home)
    grants_apply.apply_forever(server, c_dir, ["secret:NTFY_URL"], "allow_forever")
    assert _grants(c_dir) == {"secret:NTFY_URL": True}
    with authed_client(server) as c:
        listed = c.get(f"/api/conversations/{c_dir.name}/grants").json()
        assert listed["held"] == ["secret:NTFY_URL"]
        cleared = c.post(f"/api/conversations/{c_dir.name}/grants/clear",
                         json={"entity": "secret:NTFY_URL"})
        assert cleared.status_code == 200, cleared.text
    assert _grants(c_dir) == {}


def test_neither_clear_can_do_the_other_s_job(conv):
    """Each route answers 404 for a row of the other sign: withdrawing a grant must never lift a
    denial the operator set."""
    c, c_dir, slug = conv
    assert c.post(f"/api/conversations/{slug}/grants/clear",
                  json={"entity": "util:signal"}).status_code == 404
    assert c.post(f"/api/conversations/{slug}/declined/clear",
                  json={"entity": "secret:NTFY_URL"}).status_code == 404
    assert c.post(f"/api/conversations/{slug}/grants/clear",
                  json={"entity": "secret:NOPE"}).status_code == 404
    assert _grants(c_dir) == {"util:signal": False, "action:shell": False,
                              "secret:NTFY_URL": True}


def test_a_held_row_is_matched_in_the_spelling_the_file_carries(tmp_path):
    """A row the operator can see must be one they can remove, so the canonical form is tried
    beside the one sent."""
    from pathlib import Path

    server = conversation_server(tmp_path)
    expanded = str(Path.home() / "data-x")
    c_dir = bare_conversation(server.conversations_home, grants={f"fs-read:{expanded}": True})
    with authed_client(server) as c:
        slug = c_dir.name
        assert c.get(f"/api/conversations/{slug}/grants").json()["held"] == [
            f"fs-read:{expanded}"]
        out = c.post(f"/api/conversations/{slug}/grants/clear",
                     json={"entity": "fs-read:~/data-x"})
        assert out.status_code == 200, out.text
    assert _grants(c_dir) == {}


def test_the_grants_half_is_unreachable_for_an_unknown_slug_or_a_routine(conv, make_routine):
    """The two homes stay separate for the held rows as they do for the declined ones."""
    c, _c_dir, _slug = conv
    make_routine("grantr2")
    assert c.get("/api/conversations/grantr2/grants").status_code == 404
    assert c.post("/api/conversations/grantr2/grants/clear",
                  json={"entity": "secret:NTFY_URL"}).status_code == 404
    assert c.get("/api/conversations/c-nope/grants").status_code == 404
