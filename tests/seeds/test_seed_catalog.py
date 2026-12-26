"""What the shipped library offers: the two patterns the system itself needs, and one permission per power
a routine can be granted apart."""

from pathlib import Path

from rsched.library import docs
from rsched.library.workflows import list_workflows
from rsched.utils import catalog

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "library-seed"


def test_the_default_pattern_and_the_conversation_harness_are_shipped():
    """`meta` keeps a harness out of the creation catalog; the default is not one. The rest of the set
    is not pinned, since patterns are added to it."""
    tags = {w["slug"]: w["tags"] for w in list_workflows(SEED)}
    assert "meta" not in tags["general-task"]
    assert "meta" in tags["converse"]


def test_the_shipped_permissions_are_one_per_power():
    """What every routine does (memory, scripts, run history) needs none. Removing a util is apart from
    writing one, since it takes the util from every caller."""
    held = {d["slug"]: d for d in docs.list_docs(SEED / "permissions")}
    assert set(held) == {"util-authoring", "util-removal", "rule-authoring",
                         "recipe-authoring", "scheduling", "shell",
                         "outbound-mail", "browser-sessions",
                         "desktop-sessions", "darknet", "usenet",
                         "notifications", "messaging-discord", "messaging-signal",
                         "messaging-telegram", "messaging-whatsapp", "messaging-zulip"}
    assert held["util-authoring"]["requires"]["actions"] == ["write_util", "revise_util"]
    assert held["util-removal"]["requires"]["actions"] == ["remove_util"]


def test_a_messenger_permission_reserves_that_messenger_alone():
    """A tag wildcard would sweep in the other messengers, and "Signal only" could not be granted."""
    held = {d["slug"]: d["requires"] for d in docs.list_docs(SEED / "permissions")}
    for channel in ("signal", "telegram", "whatsapp", "zulip"):
        assert held[f"messaging-{channel}"]["utils"] == [f"{channel}:send"], channel
        assert not held[f"messaging-{channel}"].get("util_tags"), channel


def test_a_listing_reads_the_tags_and_a_reader_gets_the_body_without_them():
    rules = {d["slug"]: d for d in docs.list_docs(SEED / "rules")}
    assert set(rules["web-research"]["tags"]) >= {"web", "research"}
    raw = (SEED / "rules" / "web-research.md").read_text()
    assert raw.startswith("---") and docs.doc_body(raw).lstrip().startswith("# rule:")
    utils = {u["name"]: u for u in catalog.list_utils(REPO / "util-seed")}
    assert utils["pytest-run"]["tags"] == ["dev", "testing", "code"]
    assert utils["websearch"]["tags"] == ["web", "research", "search"]
    assert [n for n, u in utils.items() if len(u["tags"]) < 3] == []
