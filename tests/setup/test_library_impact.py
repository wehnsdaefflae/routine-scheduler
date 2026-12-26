"""Whom a library document reaches, and whom a change to it would break: what the preview says before
a revision or a deletion, and the token that ties a save on the Library page to that preview."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from helpers import util_src, write_util
from rsched.setup.library_impact import holders, impact, impact_lines
from surface_builders import SurfaceRig


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return SurfaceRig(tmp_path, monkeypatch)


# ---- who depends on it, and who may call it --------------------------------------------------

def test_the_routines_that_hold_a_document_are_found_by_its_kind(rig):
    rig.util("poster")
    rig.routine("holder", capabilities={"utils": ["poster"]}, rules=["care"],
                permissions=["messaging"])
    rig.routine("bystander")
    for kind, slug in (("util", "poster"), ("rule", "care"), ("permission", "messaging")):
        assert holders(rig.server, kind, slug) == ["holder"]
    assert holders(rig.server, "util", "nobody-holds-this") == []


def test_a_util_is_held_through_the_utils_that_call_it(rig):
    """A callee runs in its caller's jail, so revising it changes what the caller requires."""
    rig.util("leaf")
    rig.util("top", calls="leaf")
    rig.routine("holder", capabilities={"utils": ["top"]})
    assert holders(rig.server, "util", "leaf") == ["holder"]


@pytest.mark.parametrize(("requires", "held", "reach", "says"), [
    # nobody holds it because nobody has to
    (None, [], {"open_to_all": True, "gated_by": [], "gated_verbs": []},
     ["reserved by no permission doc — every routine (2) may call it"]),
    ("poster", ["a"], {"open_to_all": False, "gated_by": ["messaging"]}, ["binds: a"]),
    # both are true at once, and a page that said one of them would be wrong either way
    ("poster:send", ["a"], {"open_to_all": True, "gated_verbs": ["send"]},
     ["send", "every routine"]),
])
def test_who_may_call_a_util_is_not_who_holds_it(rig, requires, held, reach, says):
    rig.util("poster")
    if requires:
        rig.doc("permissions", "messaging", requires={"utils": [requires]})
    rig.routine("a", capabilities={"utils": [requires] if requires else []})
    rig.routine("b")
    result = impact(rig.server, "util", "poster", util_src("poster"))
    assert result["holders"] == held and result["reach"]["fleet"] == 2
    assert {key: result["reach"][key] for key in reach} == reach
    assert all(part in "\n".join(impact_lines(result)) for part in says)


def test_a_util_on_an_instance_with_no_routine_is_said_to_bind_none(rig):
    """"Every routine (0) may call it" would be a promise about nobody."""
    rig.util("fresh")
    assert impact_lines(impact(rig.server, "util", "fresh", util_src("fresh"))) == [
        "binds no routine yet"]


def test_a_rule_nobody_holds_binds_nobody(rig):
    """It is held by naming it, so unlike a util it reaches no one else."""
    rig.routine("a")
    rig.doc("rules", "care")
    result = impact(rig.server, "rule", "care", "# rule: care — t\n")
    assert (result["holders"], result["reach"]) == ([], None)
    assert impact_lines(result) == ["binds no routine yet"]


# ---- whom a change breaks --------------------------------------------------------------------

def test_a_new_secret_breaks_who_never_decided_and_names_who_declined(rig, monkeypatch):
    """A routine nobody touched would stop working at its next run. One that declined is counted
    with it and said in its own words: the user has answered, and nothing there is broken."""
    monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda: {"NEW_PIN": "x"})
    rig.util("signal")
    for slug, grants in (("granted", {"secret:NEW_PIN": True}), ("undecided", {}),
                         ("declined", {"secret:NEW_PIN": False})):
        rig.routine(slug, capabilities={"utils": ["signal"]}, grants=grants)
    result = impact(rig.server, "util", "signal", util_src("signal", secrets="NEW_PIN"))
    assert sorted(result["holders"]) == ["declined", "granted", "undecided"]
    assert {b["slug"] for b in result["breaks"]} == {"undecided", "declined"}
    assert result["unaffected"] == ["granted"]
    lines = impact_lines(result)
    assert any(ln.startswith("BREAKS undecided") and "NEW_PIN" in ln for ln in lines)
    assert not any(ln.startswith("BREAKS declined") for ln in lines)
    assert any("declined" in ln and "NEW_PIN" in ln and "will not work there" in ln
               for ln in lines)


def test_a_harmless_revision_breaks_nobody(rig):
    rig.util("poster")
    rig.routine("holder", capabilities={"utils": ["poster"]})
    result = impact(rig.server, "util", "poster", util_src("poster") + "# a comment\n")
    assert result["breaks"] == [] and result["unaffected"] == ["holder"]
    assert impact_lines(result) == ["binds: holder", "breaks none of them"]


def test_a_new_store_breaks_whoever_may_not_write_there(rig):
    rig.util("sig")
    rig.routine("rooted", capabilities={"utils": ["sig"]}, fs_write_roots=["/srv/store"])
    rig.routine("rootless", capabilities={"utils": ["sig"]})
    result = impact(rig.server, "util", "sig", util_src("sig", fs="rw /srv/store"))
    assert [b["slug"] for b in result["breaks"]] == ["rootless"]


def test_what_a_rule_newly_expects_only_warns_its_holders(rig):
    """An expectation is advice, and a revision may not turn it into a refusal."""
    rig.doc("rules", "status-page")
    rig.routine("publisher", rules=["status-page"])
    result = impact(rig.server, "rule", "status-page",
                    "---\ntags: [a, b, c]\nexpects:\n  fs-write: ['*']\n---\n"
                    "# rule: status page — x\n")
    (broken,) = result["breaks"]
    assert broken["slug"] == "publisher" and broken["gains"]
    assert all(gain.startswith("interrupts:") for gain in broken["gains"])


def test_deleting_a_util_breaks_no_caller_that_then_needs_less(rig):
    """The secret its caller inherited goes with it."""
    rig.util("leaf", secrets="LEAF_TOKEN")
    rig.util("top", calls="leaf")
    rig.routine("holder", capabilities={"utils": ["top"]})
    result = impact(rig.server, "util", "leaf", None)
    assert result["holders"] == ["holder"] and result["breaks"] == []


def test_a_preview_leaves_the_library_as_it_was(rig):
    rig.util("sig", secrets="OLD")
    rig.routine("holder", capabilities={"utils": ["sig"]})
    impact(rig.server, "util", "sig", util_src("sig", secrets="NEW"))
    live = rig.server.libraries_home / "utils" / "sig" / "main.py"
    assert live.read_text(encoding="utf-8") == util_src("sig", secrets="OLD")


# ---- the token that confirms a save ----------------------------------------------------------

def test_the_token_changes_with_whom_and_with_what_it_breaks(rig):
    """It confirms the impact somebody was shown, so a preview of one may not confirm another."""
    def preview(secret: str) -> dict:
        return impact(rig.server, "util", "sig", util_src("sig", secrets=secret))

    rig.util("sig")
    rig.routine("a", capabilities={"utils": ["sig"]})
    first = preview("ONE_PIN")
    assert preview("ONE_PIN")["digest"] == first["digest"]
    other = preview("OTHER_PIN")
    assert [b["slug"] for b in first["breaks"]] == [b["slug"] for b in other["breaks"]] == ["a"]
    assert first["digest"] != other["digest"]
    rig.routine("b", capabilities={"utils": ["sig"]})
    assert preview("ONE_PIN")["digest"] != first["digest"]


@pytest.fixture
def library(api_client, monkeypatch):
    """The Library page over one util and the one routine that holds it."""
    client, tmp_path = api_client
    monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda: {"NEW_PIN": "x"})
    home = client.app.state.server.libraries_home
    for sub in ("utils", "permissions", "rules"):
        (home / sub).mkdir(parents=True, exist_ok=True)
    write_util(SimpleNamespace(libraries_home=home), "sig")
    holder = tmp_path / "routines" / "holder"
    holder.mkdir(parents=True)
    (holder / "routine.yaml").write_text("description: t\ncapabilities: {utils: [sig]}\n",
                                         encoding="utf-8")
    return client


def test_a_save_that_breaks_somebody_needs_the_token_of_its_preview(library):
    """A run's revision is approved by question. The page has none, so without the token a hand
    edit would reach every holder unannounced."""
    breaking = util_src("sig", secrets="NEW_PIN")
    url = "/api/library/utils/sig"
    preview = library.post(f"{url}/impact", json={"content": breaking}).json()
    assert [b["slug"] for b in preview["breaks"]] == ["holder"]
    blind = library.put(url, json={"content": breaking})
    assert blind.status_code == 409
    assert "NEW_PIN" in blind.text and preview["digest"] in blind.text
    stale = library.put(url, json={"content": breaking, "impact_digest": "0" * 16})
    assert stale.status_code == 409
    assert "NEW_PIN" not in library.get(url).json()["content"]
    saved = library.put(url, json={"content": breaking, "impact_digest": preview["digest"]})
    assert saved.status_code == 200, saved.text
    assert "NEW_PIN" in library.get(url).json()["content"]


def test_a_harmless_save_needs_no_token(library):
    """Asked for at every edit, it would be pasted unread."""
    ok = library.put("/api/library/utils/sig", json={"content": util_src("sig") + "# tweak\n"})
    assert ok.status_code == 200, ok.text
