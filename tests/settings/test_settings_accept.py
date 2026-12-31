"""A settings pattern is a reference and never a layer: following one proposes its values, and nothing
reaches the routine but the one accept, which lands everything the user kept or none of it."""

from __future__ import annotations

import shutil

import pytest
import yaml

from pattern_seeds import SEED
from rsched.authoring.scaffold import scaffold
from rsched.config import ServerConfig
from rsched.core.paths import read_yaml
from rsched.library import patterns as pattern_files
from rsched.settings import drafts, fields, patterns

SETTINGS = "/api/routines/alpha/settings"
DOC = {"title": "Watcher", "summary": "watches things", "workflow": "watch-and-digest",
       "settings": {"keep_runs": 12, "improve": False}}


@pytest.fixture
def config(api_client, make_routine):
    """The routine.yaml of `alpha`, which follows no pattern; the library holds `watcher`."""
    patterns.create(api_client[1] / "library", "watcher", DOC)
    return make_routine("alpha") / "routine.yaml"


@pytest.fixture
def client(api_client, config):
    return api_client[0]


@pytest.fixture
def library(api_client):
    return api_client[1] / "library"


def test_following_a_pattern_is_proposed_not_written(client, config):
    """Taking the proposal back leaves the routine as it was, following nothing."""
    before = config.read_bytes()
    draft = client.post(f"{SETTINGS}/follow", json={"pattern": "watcher"}).json()["draft"]
    assert draft["pattern"] == "watcher"
    assert {k: v["value"] for k, v in draft["changes"].items()} == DOC["settings"]
    assert client.get(SETTINGS).json()["draft"] == draft and config.read_bytes() == before
    assert client.delete(f"{SETTINGS}/draft").status_code == 200
    assert client.get(SETTINGS).json()["draft"] is None and config.read_bytes() == before


def test_one_accept_lands_every_kept_change_and_clears_the_proposal(client, config):
    """Whichever file owns the setting."""
    client.post(f"{SETTINGS}/follow", json={"pattern": "watcher"})
    answer = client.post(SETTINGS, json={"pattern": "watcher", "changes": {
        **DOC["settings"], "triggers": [{"type": "webhook", "cooldown_s": 900}],
        "finish_line": {"outcomes": [{"text": "digest sent", "judge": "run"}],
                        "until": "2027-01-01"}}})
    assert answer.status_code == 200, answer.text
    raw, page = read_yaml(config), answer.json()
    assert raw["retention"]["keep_runs"] == 12 and raw["improve"] is False
    assert raw["pattern"] == "watcher" and [t["type"] for t in raw["triggers"]] == ["webhook"]
    assert page["draft"] is None and page["overrides"] == []
    finish = page["fields"]["finish_line"]
    assert (finish["outcomes"][0]["text"], finish["until"]) == ("digest sent", "2027-01-01")


@pytest.mark.parametrize("refused", [
    {"finish_line": {"outcomes": [{"text": "launched", "judge": "date"}]}},   # and no date
    {"triggers": [{"type": "imap", "cooldown_s": 60}]},
    {"colour": "red"},
])
def test_an_accept_refused_over_one_change_lands_none(client, config, refused):
    """Three writers own the settings between them. Checked one after the other as each is
    written, the page would show an accept as refused that had half landed."""
    client.post(f"{SETTINGS}/follow", json={"pattern": "watcher"})
    before = config.read_bytes()
    answer = client.post(SETTINGS, json={"changes": {"keep_runs": 12, **refused}})
    assert answer.status_code in (400, 422), answer.text
    assert config.read_bytes() == before
    assert not (config.parent / "state" / "finish-line.json").exists()
    assert client.get(SETTINGS).json()["draft"] is not None


def test_a_pattern_changed_later_changes_no_routine_that_follows_it(client, config, library):
    """The page shows where the two now differ, and the values stay the routine's own."""
    client.post(SETTINGS, json={"pattern": "watcher", "changes": DOC["settings"]})
    before = config.read_bytes()
    assert client.get(SETTINGS).json()["overrides"] == []
    path = pattern_files.home(library) / "watcher.yaml"
    path.write_text(yaml.safe_dump({**DOC, "settings": {"keep_runs": 99, "improve": False}}),
                    encoding="utf-8")
    page = client.get(SETTINGS).json()
    assert (page["fields"]["keep_runs"], page["overrides"]) == (12, ["keep_runs"])
    assert page["draft"] is None and config.read_bytes() == before


def test_an_accept_keeps_the_identity_of_a_trigger_it_did_not_change(client, config):
    """The page sends back the rows it was shown, defaults spelled out where the file leaves them
    out. Whoever holds the webhook's address must be able to go on using it."""
    client.post(SETTINGS, json={"changes": {"triggers": [
        {"type": "webhook", "cooldown_s": 60}]}})
    token = read_yaml(config)["triggers"][0]["token"]
    shown = client.get(SETTINGS).json()["fields"]["triggers"]
    answer = client.post(SETTINGS, json={"changes": {"triggers": [
        *shown, {"type": "webhook", "cooldown_s": 900}]}})
    assert answer.status_code == 200, answer.text
    rows = {t["cooldown_s"]: t["token"] for t in read_yaml(config)["triggers"]}
    assert set(rows) == {60, 900} and rows[60] == token


def test_a_pattern_holding_what_the_accept_would_refuse_is_refused_at_the_click(client, library):
    """One edited by hand, or stored before the check: refused on the accept, it would cost every
    other change."""
    (pattern_files.home(library) / "odd.yaml").write_text(yaml.safe_dump(
        {**DOC, "settings": {"connections": {"edu-mail": {"scopes": ["read"]}},
                             "keep_runs": 12}}), encoding="utf-8")
    answer = client.post(f"{SETTINGS}/follow", json={"pattern": "odd"})
    assert answer.status_code == 422 and "connections" in answer.text
    assert client.get(SETTINGS).json()["draft"] is None


def test_a_routines_settings_become_a_pattern_once(client, config):
    """Offered while no pattern holds the same values, and gone when one does."""
    page = client.get(SETTINGS).json()
    assert page["save_as_enabled"] is True and page["pattern"] is None
    page = client.post("/api/routines/alpha/patterns",
                       json={"title": "Alpha kind", "summary": "what alpha is"}).json()
    assert page["pattern"]["slug"] == "alpha-kind" == read_yaml(config)["pattern"]
    assert page["save_as_enabled"] is False and page["identical"] == ["alpha-kind"]
    assert client.post("/api/routines/alpha/patterns",
                       json={"title": "Copy", "summary": "same"}).status_code == 409


def test_deleting_a_pattern_releases_its_followers_and_keeps_their_values(client, config):
    client.post(SETTINGS, json={"pattern": "watcher", "changes": DOC["settings"]})
    before = read_yaml(config)
    assert client.delete("/api/patterns/watcher").json()["released"] == ["alpha"]
    assert read_yaml(config) == {k: v for k, v in before.items() if k != "pattern"}
    assert client.get("/api/patterns").json()["patterns"] == []


def test_a_broken_pattern_file_leaves_the_pages_up_and_can_be_deleted(client, library):
    """Lint names it and every listing passes it over, so the delete must not ask a reader that
    cannot use the file whether it is there."""
    broken = pattern_files.home(library) / "broken.yaml"
    broken.write_text("summary: [x\n", encoding="utf-8")
    listed = client.get("/api/patterns")
    assert listed.status_code == client.get(SETTINGS).status_code == 200
    assert [p["slug"] for p in listed.json()["patterns"]] == ["watcher"]
    answer = client.delete("/api/patterns/broken")
    assert answer.status_code == 200 and answer.json()["released"] == []
    assert not broken.exists()
    assert client.delete("/api/patterns/broken").status_code == 404


def test_the_pattern_list_carries_the_settings_the_library_renders(client):
    meta = client.get("/api/patterns").json()["meta"]
    assert [f["key"] for f in meta] == [f.key for f in fields.FIELDS]
    assert {f["key"]: f["label"] for f in meta}["fs_write_roots"] == "Read-write roots"


def test_a_new_routine_waits_for_a_click_on_its_patterns_grants(tmp_path):
    """Which secrets a routine receives is asked first: written at creation, the pattern would be
    what granted them. The rest of it is saved."""
    server = ServerConfig(libraries_home=tmp_path / "library", routines_home=tmp_path / "routines")
    server.routines_home.mkdir()
    for kind in ("workflows", "rules", "permissions"):
        shutil.copytree(SEED / kind, server.libraries_home / kind,
                        ignore=shutil.ignore_patterns("__pycache__"))
    patterns.create(server.libraries_home, "granting", {
        **DOC, "workflow": "general-task",
        "settings": {"rules": ["ask-policy"], "grants": {"secret:FOO_KEY": True}}})
    raw = read_yaml(scaffold(server, slug="newbie", name="Newbie", instruction="Do the thing.",
                             workflow_slug="general-task", pattern="granting") / "routine.yaml")
    assert raw["pattern"] == "granting" and raw["rules"] == ["ask-policy"]
    assert not raw.get("grants")
    waiting = drafts.read(server.routines_home, "newbie")["changes"]
    assert waiting["grants"]["value"] == {"secret:FOO_KEY": True}


def test_a_change_that_has_landed_is_not_pending(tmp_path):
    drafts.write(tmp_path, "r", pattern="watcher", message="check", source="test", changes={
        "keep_runs": {"value": 10, "reason": "less"}, "rules": {"value": ["a"], "reason": "x"}})
    left = drafts.prune(tmp_path, "r", {"keep_runs": 10, "rules": []}, assigned="")
    assert set(left["changes"]) == {"rules"}
    assert drafts.prune(tmp_path, "r", {"keep_runs": 10, "rules": ["a"]},
                        assigned="watcher") is None
    assert drafts.read(tmp_path, "r") is None


# -- the accept carries the values it was computed against ---------------------------------------


def test_an_accept_whose_base_moved_is_refused_whole(client, config):
    """A page loaded before a later decision must not overwrite it.

    The console sends, beside the changes, what each changed field held when the page was read.
    A field decided since — by the operator, by another page, by a routine's own patch — is a
    newer decision than the click, and the whole accept is refused rather than half-applied.
    """
    before = client.get(SETTINGS).json()["fields"]["keep_runs"]
    assert client.post(SETTINGS, json={"changes": {"keep_runs": 12}}).status_code == 200
    stale = client.post(SETTINGS, json={"changes": {"keep_runs": 30},
                                        "base": {"keep_runs": before}})
    assert stale.status_code == 409, stale.text
    assert "Retention" in stale.text and "newer decision" in stale.text
    assert read_yaml(config)["retention"]["keep_runs"] == 12


def test_a_base_that_still_holds_applies(client, config):
    """The guard refuses a stale accept only — a current one lands as before."""
    now = client.get(SETTINGS).json()["fields"]["keep_runs"]
    answer = client.post(SETTINGS, json={"changes": {"keep_runs": 9}, "base": {"keep_runs": now}})
    assert answer.status_code == 200, answer.text
    assert read_yaml(config)["retention"]["keep_runs"] == 9


def test_a_base_names_only_the_fields_the_page_read(client, config):
    """A base naming a field this accept does not change still guards it: the page read it, so a
    decision made on it since is newer than the click."""
    assert client.post(SETTINGS, json={"changes": {"improve": False}}).status_code == 200
    stale = client.post(SETTINGS, json={"changes": {"keep_runs": 7},
                                        "base": {"improve": True}})
    assert stale.status_code == 409, stale.text
    assert read_yaml(config)["retention"]["keep_runs"] != 7


def test_the_page_says_whether_this_process_understands_the_base(client, config):
    """`static/` is served from disk and the process is whatever the daemon booted with, so a
    console newer than the process must be able to tell (F696). Without the flag the new page
    would post a field the old model forbids, and every accept would 422."""
    assert client.get(SETTINGS).json()["accept_guards_base"] is True


def test_an_accept_without_a_base_applies_as_before(client, config):
    """The guard asserts nothing when the caller sends no base — every API caller keeps working."""
    assert client.post(SETTINGS, json={"changes": {"keep_runs": 14}}).status_code == 200
    assert read_yaml(config)["retention"]["keep_runs"] == 14
