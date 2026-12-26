"""What a conversation's page reads about its family: the parent it was forked from, the branches
forked from it, and what became of each — running, finished, handed back or deleted."""

from __future__ import annotations

import shutil

import pytest

from conversation_events import finished_conversation
from rsched.messages import inbox
from rsched.runs import branches
from rsched.runs import conversations as conv_mod
from servers import authed_client, seeded_server


@pytest.fixture
def server(tmp_path):
    return seeded_server(tmp_path)


@pytest.fixture
def client(server):
    with authed_client(server) as c:
        yield c


@pytest.fixture
def parent(server):
    return finished_conversation(server)


@pytest.fixture
def branch(server, parent):
    """The parent's one branch, on disk."""
    return branches.fork_conversation(server, parent_dir=parent, parent_slug="c-p", at_turn=1,
                                      name="Other path")["dir"]


def test_a_hand_back_is_read_while_it_waits_and_after_a_reply_took_it(server, parent, branch):
    """Its message has two homes, the parent's inbox and then the run that consumed it. Reading
    only the first would make "handed back" vanish the moment the parent answers."""
    assert branches.handed_back(parent, branch.name) is False
    branches.hand_back(server, branch_dir=branch, slug=branch.name, summary="B wins")
    assert branches.handed_back(parent, branch.name) is True
    inbox.drain_messages(parent, parent / "runs" / "20261124-150500" / "consumed")
    assert not list((parent / "inbox").glob("msg-*.json"))
    assert branches.handed_back(parent, branch.name) is True


def test_another_channels_message_is_not_a_hand_back(tmp_path):
    """The parent's inbox carries everybody's freight, so the name alone does not decide."""
    inbox.file_message(tmp_path, "not a hand-back", via="background",
                       name="branch-kid-20261124-150000")
    assert branches.handed_back(tmp_path, "kid") is False


@pytest.mark.parametrize("content", [None, "{not json"])
def test_no_message_or_an_unreadable_one_is_no_hand_back(tmp_path, content):
    """A page must not fail over either: a conversation may have no inbox at all, and an operator
    can leave anything in one."""
    if content is not None:
        (tmp_path / "inbox").mkdir()
        (tmp_path / "inbox" / "msg-branch-kid-20261124-150000.json").write_text(
            content, encoding="utf-8")
    assert branches.handed_back(tmp_path, "kid") is False


def test_a_branchs_row_adds_what_became_of_it_to_what_it_is(tmp_path):
    """State and stamp come from the listing the page already holds, with no second walk of the
    homes. A slug it does not carry, a deleted branch, reads as `new`."""
    listing = {"kid": {"state": "running", "updated": "20261124-150000"}}
    row = {"slug": "kid", "name": "Kid", "turn": 3, "forked": "20261124-140000"}
    assert branches.branch_row(row, tmp_path, listing) == {
        **row, "state": "running", "updated": "20261124-150000", "handed_back": False}
    assert branches.branch_row({"slug": "gone"}, tmp_path, listing) == {
        "slug": "gone", "state": "new", "updated": "", "handed_back": False}


def test_the_family_carries_both_directions_and_the_state_of_each(server, client, parent, branch):
    """The way back is offered as readily as the way down, and the state is the relative's own: a
    constant would tell the reader nothing about whether a branch is still working."""
    branches.hand_back(server, branch_dir=branch, slug=branch.name, summary="B wins")
    down = client.get("/api/conversations/c-p/lineage").json()
    assert down["parent"] is None
    (row,) = down["branches"]
    assert (row["slug"], row["name"], row["turn"]) == (branch.name, "Other path", 1)
    assert row["handed_back"] is True and row["state"] == "finished" and row["updated"]
    up = client.get(f"/api/conversations/{branch.name}/lineage").json()["parent"]
    assert (up["slug"], up["turn"], up["exists"], up["state"]) == ("c-p", 1, True, "finished")
    assert up["updated"]


def test_a_conversation_with_no_family_answers_empty(server, client):
    conv_mod.create_conversation(server, slug="c-lonely", first_message="alone")
    got = client.get("/api/conversations/c-lonely/lineage")
    assert got.status_code == 200, got.text
    assert got.json() == {"parent": None, "branches": []}


def test_a_deleted_parent_is_reported_not_hidden(client, parent, branch):
    shutil.rmtree(parent)
    up = client.get(f"/api/conversations/{branch.name}/lineage").json()["parent"]
    assert up["slug"] == "c-p" and up["exists"] is False


def test_a_parent_whose_config_does_not_parse_still_exists(client, parent, branch):
    """`exists` is about the conversation, which the list still shows, so the way back leads
    there."""
    (parent / "routine.yaml").write_text("name: [unclosed\n", encoding="utf-8")
    up = client.get(f"/api/conversations/{branch.name}/lineage").json()["parent"]
    assert (up["slug"], up["name"], up["exists"]) == ("c-p", "c-p", True)


def test_one_broken_conversation_does_not_cost_another_its_family(server, client, branch):
    """The route reads every conversation's config to find the branches, and `read_yaml` raises on
    a file that does not parse."""
    for slug, text in (("c-broken", "name: [unclosed\n"), ("c-list", "- a\n- b\n")):
        (server.conversations_home / slug).mkdir()
        (server.conversations_home / slug / "routine.yaml").write_text(text, encoding="utf-8")
    down = client.get("/api/conversations/c-p/lineage")
    assert down.status_code == 200, down.text
    assert [row["slug"] for row in down.json()["branches"]] == [branch.name]
