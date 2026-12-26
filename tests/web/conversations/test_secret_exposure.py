"""A conversation's exposure to the shared secret store: exposed, withheld or undecided, one
`secret:` row per name."""

from __future__ import annotations

import pytest
import yaml

from decision_builders import bare_conversation, conversation_server
from servers import authed_client

EXPOSE = "/api/conversations/{slug}/secret-exposure"


def _grants(conv) -> dict:
    raw = yaml.safe_load((conv / "routine.yaml").read_text(encoding="utf-8")) or {}
    return raw.get("grants") or {}


@pytest.fixture
def conv(tmp_path):
    """A conversation carrying one row of every sign already — what a write must not disturb."""
    server = conversation_server(tmp_path)
    c_dir = bare_conversation(server.conversations_home,
                              grants={"util:signal": False, "secret:ZULIP_API_KEY": True})
    with authed_client(server) as c:
        yield c, c_dir, c_dir.name


def test_a_secret_can_be_pre_exposed_before_any_run_asks(conv):
    """The operator hands a secret over ahead of its first use: the engine reads the true row and
    the util call receives the value."""
    c, c_dir, slug = conv
    out = c.put(EXPOSE.format(slug=slug), json={"name": "NTFY_URL", "expose": True})
    assert out.status_code == 200, out.text
    assert out.json()["exposure"] == {"NTFY_URL": True, "ZULIP_API_KEY": True}
    assert _grants(c_dir)["secret:NTFY_URL"] is True


def test_the_three_states_are_all_reachable_and_undecided_removes_the_row(conv):
    """The third state is the ABSENCE of a row, so it deletes rather than writing `null`."""
    c, c_dir, slug = conv
    c.put(EXPOSE.format(slug=slug), json={"name": "NTFY_URL", "expose": False})
    assert _grants(c_dir)["secret:NTFY_URL"] is False
    # withheld → exposed, in one press, as the routine page's select does
    c.put(EXPOSE.format(slug=slug), json={"name": "NTFY_URL", "expose": True})
    assert _grants(c_dir)["secret:NTFY_URL"] is True
    back = c.put(EXPOSE.format(slug=slug), json={"name": "NTFY_URL", "expose": None})
    assert back.status_code == 200, back.text
    assert "secret:NTFY_URL" not in _grants(c_dir)
    assert back.json()["exposure"] == {"ZULIP_API_KEY": True}


def test_one_named_row_is_written_and_every_other_row_survives(conv):
    """The panel writes on click and cannot re-read first, so replacing the mapping would drop a
    row that landed in between."""
    c, c_dir, slug = conv
    assert c.put(EXPOSE.format(slug=slug),
                 json={"name": "GMAIL_ADDRESS", "expose": True}).status_code == 200
    assert _grants(c_dir) == {"util:signal": False, "secret:ZULIP_API_KEY": True,
                              "secret:GMAIL_ADDRESS": True}
    assert c.put(EXPOSE.format(slug=slug),
                 json={"name": "ZULIP_API_KEY", "expose": None}).status_code == 200
    assert _grants(c_dir) == {"util:signal": False, "secret:GMAIL_ADDRESS": True}


def test_the_row_it_writes_is_the_row_a_decisions_allow_forever_writes(tmp_path):
    """Two spellings of one decision would let the engine honour one and not the other."""
    from rsched.permissions import grants_apply

    server = conversation_server(tmp_path)
    by_click = bare_conversation(server.conversations_home, slug="c-20261105-130000")
    grants_apply.apply_forever(server, by_click, ["secret:NTFY_URL"], "allow_forever")

    by_dial = bare_conversation(server.conversations_home, slug="c-20261105-140000")
    with authed_client(server) as c:
        out = c.put(EXPOSE.format(slug=by_dial.name), json={"name": "NTFY_URL", "expose": True})
        assert out.status_code == 200, out.text
    assert _grants(by_dial) == _grants(by_click) == {"secret:NTFY_URL": True}


def test_no_class_but_secret_is_reachable_through_this_route(conv):
    """The key is built from a validated store name, so no row of another class can be written or
    cleared here."""
    c, c_dir, slug = conv
    for bad in ("util:signal", "secret:NTFY_URL", "fs-read:~/x", "NOT A NAME", "", "9LIVES"):
        out = c.put(EXPOSE.format(slug=slug), json={"name": bad, "expose": True})
        assert out.status_code == 400, (bad, out.status_code, out.text)
    assert _grants(c_dir) == {"util:signal": False, "secret:ZULIP_API_KEY": True}


def test_a_stray_key_in_the_body_is_refused(conv):
    """A key dropped in silence would read as written."""
    c, c_dir, slug = conv
    out = c.put(EXPOSE.format(slug=slug),
                json={"name": "NTFY_URL", "expose": True, "entity": "secret:NTFY_URL"})
    assert out.status_code == 422, out.text
    assert "secret:NTFY_URL" not in _grants(c_dir)


def test_the_reader_answers_with_the_rows_this_conversation_carries(conv):
    """The store's own names are the settings endpoint's, which a run's token may not read, so
    they are not mirrored here."""
    c, _c_dir, slug = conv
    body = c.get(EXPOSE.format(slug=slug)).json()
    assert body["slug"] == slug
    assert body["exposure"] == {"ZULIP_API_KEY": True}


def test_an_unknown_slug_or_a_routine_is_unreachable_and_creates_nothing(conv, make_routine):
    """A mistyped slug must not materialize a config file holding grants for nobody."""
    c, _c_dir, _slug = conv
    make_routine("expr")
    assert c.get(EXPOSE.format(slug="expr")).status_code == 404
    assert c.put(EXPOSE.format(slug="expr"),
                 json={"name": "NTFY_URL", "expose": True}).status_code == 404
    assert c.get(EXPOSE.format(slug="c-nope")).status_code == 404
    assert c.put(EXPOSE.format(slug="c-nope"),
                 json={"name": "NTFY_URL", "expose": True}).status_code == 404
