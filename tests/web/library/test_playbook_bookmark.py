"""A playbook can be MARKED, and the marked ones come first. Mark asked for it in his own words:
"I wanna be able to bookmark particular conversation templates / presets" (F1115). The mark lives
in the playbook's own MAIN.md, so it survives a restart, a different browser — and a revision of
the playbook from a conversation, which rewrites that file whole."""

from __future__ import annotations

import pytest

from rsched.core.frontmatter import parse_lenient
from rsched.library import playbooks
from servers import authed_client, seeded_server

SEEDED = "research-and-report"


@pytest.fixture
def server(tmp_path):
    return seeded_server(tmp_path, kinds=("workflows", "rules", "permissions", "playbooks"))


@pytest.fixture
def client(server):
    with authed_client(server) as c:
        yield c, server


def _make(home, slug: str, *, title: str = "", marked: bool = False) -> None:
    meta = {"slug": slug, "title": title or slug, "when": "when it fits", "tags": ["x"],
            "axis": "the thing that varies"}
    if marked:
        meta[playbooks.BOOKMARK] = True
    playbooks.write_playbook(home, slug, main=playbooks.compose_main(meta, "## Brief\n\nDo it."))


def _meta(home, slug: str) -> dict:
    meta, _body = parse_lenient((playbooks.playbooks_dir(home) / slug / "MAIN.md")
                                .read_text(encoding="utf-8"))
    return meta


def test_marking_a_playbook_is_stored_in_its_own_main(client):
    """Server-side, so a different browser and a restarted daemon both show it."""
    c, server = client
    home = server.libraries_home
    r = c.put(f"/api/playbooks/{SEEDED}/bookmark", json={"bookmarked": True})
    assert r.status_code == 200, r.text
    assert r.json()["bookmarked"] is True
    assert _meta(home, SEEDED)[playbooks.BOOKMARK] is True
    # and the catalog every reader uses says so
    listed = {p["slug"]: p for p in c.get("/api/playbooks").json()["playbooks"]}
    assert listed[SEEDED]["bookmarked"] is True


def test_unmarking_leaves_no_key_behind(client):
    """An unmarked playbook reads exactly as one that was never marked: no `bookmarked: false`
    for a reader to interpret."""
    c, server = client
    home = server.libraries_home
    c.put(f"/api/playbooks/{SEEDED}/bookmark", json={"bookmarked": True})
    r = c.put(f"/api/playbooks/{SEEDED}/bookmark", json={"bookmarked": False})
    assert r.status_code == 200, r.text
    assert playbooks.BOOKMARK not in _meta(home, SEEDED)
    listed = {p["slug"]: p for p in c.get("/api/playbooks").json()["playbooks"]}
    assert listed[SEEDED]["bookmarked"] is False


def test_the_catalog_puts_the_marked_ones_first_then_by_slug(client):
    """The ordering is the catalog's own, so the picker, the Library tab and an agent agree
    without sorting again — and the one he reaches for weekly is at the top."""
    c, server = client
    home = server.libraries_home
    for slug in ("aaa-first-by-name", "mmm-middle", "zzz-last-by-name"):
        _make(home, slug)
    c.put("/api/playbooks/zzz-last-by-name/bookmark", json={"bookmarked": True})
    c.put("/api/playbooks/mmm-middle/bookmark", json={"bookmarked": True})
    order = [p["slug"] for p in c.get("/api/playbooks").json()["playbooks"]]
    assert order[:2] == ["mmm-middle", "zzz-last-by-name"], order
    assert order[2] == "aaa-first-by-name", order


def test_a_revision_that_rewrites_main_keeps_the_mark(server):
    """THE TRAP F1115 NAMES: a distillation and a hand edit both compose MAIN.md whole and know
    nothing of a mark, so `update playbook` from a conversation would silently unmark it. The
    store keeps it, because the mark is the store's."""
    home = server.libraries_home
    _make(home, "kept", marked=True)
    rewritten = playbooks.compose_main(
        {"slug": "kept", "title": "Kept", "when": "revised", "tags": [], "axis": "a"},
        "## Brief\n\nRevised from a conversation.")
    playbooks.write_playbook(home, "kept", main=rewritten)
    assert _meta(home, "kept")[playbooks.BOOKMARK] is True
    assert "revised" in _meta(home, "kept")["when"]     # the revision itself still landed


def test_a_write_that_states_the_mark_itself_is_the_newer_word(server):
    """The carry-across must not overrule an explicit one, or `set_bookmark` could never clear
    it and a hand edit could never set it."""
    home = server.libraries_home
    _make(home, "explicit", marked=True)
    text = (playbooks.playbooks_dir(home) / "explicit" / "MAIN.md").read_text(encoding="utf-8")
    playbooks.write_playbook(home, "explicit",
                             main=text.replace("bookmarked: true", "bookmarked: false"))
    assert _meta(home, "explicit").get(playbooks.BOOKMARK) is False


def test_marking_a_playbook_that_is_not_there_is_a_404(client):
    c, _server = client
    assert c.put("/api/playbooks/no-such-thing/bookmark",
                 json={"bookmarked": True}).status_code == 404
    assert c.put("/api/playbooks/..%2F/bookmark", json={"bookmarked": True}).status_code == 404


def test_nothing_changes_for_a_library_nobody_marks(client):
    """An unmarked library lists exactly as before: by slug, with the key absent everywhere."""
    c, server = client
    for slug in ("bbb", "aaa"):
        _make(server.libraries_home, slug)
    items = c.get("/api/playbooks").json()["playbooks"]
    assert [p["slug"] for p in items] == sorted(p["slug"] for p in items)
    assert not any(p["bookmarked"] for p in items)
