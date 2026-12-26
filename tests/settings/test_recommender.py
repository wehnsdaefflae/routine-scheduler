"""The model's proposals for one routine: which pattern it should follow, what it is told of each
setting, and what is kept of its answer."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from rsched.settings import recommend


@pytest.fixture
def server(tmp_path):
    return SimpleNamespace(permissions_home=tmp_path / "p", rules_home=tmp_path / "r",
                           routines_home=tmp_path / "routines", libraries_home=tmp_path / "l")


@pytest.mark.parametrize(("workflow", "reply", "chosen"), [
    ("unmatched", {"pattern": "daily-operator"}, "daily-operator"),
    ("unmatched", {"pattern": "not-a-pattern"}, "one-job"),
    ("unmatched", None, "one-job"),
    ("maintain", None, "code-maintainer"),
], ids=["the pick", "a pick of nothing", "no answer", "the only one on the workflow"])
def test_a_routine_follows_the_pick_or_the_neutral_pattern(
        server, monkeypatch, workflow, reply, chosen):
    monkeypatch.setattr(recommend.patterns, "list_all", lambda _home: [
        {"slug": slug, "workflow": flow, "summary": slug, "when": ""} for slug, flow in (
            ("code-maintainer", "maintain"), ("daily-operator", "operate"),
            ("one-job", "one-job"))])
    monkeypatch.setattr(recommend, "ask_json", lambda *_a, **_k: (reply, ""))
    assert recommend.choose(server, workflow=workflow, name="n", task="t") == chosen


# ---- what the model is told ------------------------------------------------------------------

def _told(server, *settings: str) -> str:
    return recommend._prompt(server, "storefront", {}, None, "maintain the web UI", list(settings))


def test_the_model_is_told_the_form_of_a_grant(server):
    """A setup line naming a secret reads like a bucket to fill, which the accept refuses."""
    text = _told(server, "grants")
    assert "secret:EDU_USER" in text and "NEVER a plural bucket" in text
    assert '{"secrets": ["EDU_USER"]} is refused' in text


def test_the_model_is_told_what_each_permission_changes(server):
    """Or it proposes one for what its own text says needs none. One that reserves a util's verb
    is a standing approval, and says so."""
    server.permissions_home.mkdir()
    (server.permissions_home / "android-actuation.md").write_text(
        "---\neffect:\n  with: may tap and type on the device\n"
        "  without: observes and navigates the device; every tap is refused at the gate\n"
        "  when: a change must be verified by pressing a button\n"
        "requires:\n  utils: [android:act]\n---\n"
        "# permission: android-actuation — act on an attached Android device\n",
        encoding="utf-8")
    text = _told(server, "permissions")
    assert "WITH: may tap and type on the device" in text
    assert "WITHOUT: observes and navigates the device" in text
    assert "RESERVES android:act" in text and "STANDING pre-approval" in text
    assert "its WITHOUT line does not already allow" in text
    assert f"own directory is {server.routines_home / 'storefront'}" in text
    assert "ABSOLUTE paths" in text


def test_the_model_is_told_which_day_each_number_is(server):
    """A schedule counts from Sunday and a gate's check from Monday. Told only the names, the model
    puts Monday's duty on Tuesday. A check's parameters come with what they mean."""
    text = _told(server, "run_gate", "schedule")
    assert "0 = Monday" in text and "0=Sunday" in text
    assert "json:<dotted.path>" in text
    assert "max_quiet: " in text and "days (int, required)" in text


# ---- what is kept of its answer --------------------------------------------------------------

def test_the_routines_own_directory_is_never_proposed(server, monkeypatch):
    """Every run writes there already, and the relative spelling would be refused with the whole
    draft. Dropped before the value is judged, it leaves the real folder beside it."""
    reply = {"changes": [
        {"field": "fs_write_roots", "value_json": json.dumps(["work", "/srv/storefront"]),
         "reason": "r"},
        {"field": "fs_read_roots", "value_json": json.dumps(["state"]), "reason": "r"}]}
    monkeypatch.setattr(recommend, "ask_json", lambda *_a, **_k: (reply, ""))
    assert recommend.recommend(
        server, slug="storefront", saved={"fs_read_roots": [], "fs_write_roots": []}, pattern=None,
        context="maintain the web UI") == {"fs_write_roots": {"value": ["/srv/storefront"],
                                                              "reason": "r"}}


def test_an_own_folder_is_told_by_where_it_is_and_kept_if_already_held(tmp_path):
    own = tmp_path / "storefront"
    assert recommend.without_own_dir(
        ["work", f"{own}/state", str(own), "/srv/storefront", "../x"], own, []) == [
            "/srv/storefront", "../x"]
    assert recommend.without_own_dir([str(own)], own, [str(own)]) == [str(own)]
