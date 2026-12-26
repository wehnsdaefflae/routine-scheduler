"""`PATCH /api/routines/{slug}`, the one door to a routine's config: what it writes, that it
answers with exactly the fields it applied, and that what it refuses changes nothing.
"""

from __future__ import annotations

import pytest

from decision_builders import tiny_window_model
from helpers import routine_yaml
from rsched.config import DELIBERATION_LEVELS, load_routine
from rsched.core.paths import read_json
from rsched.fleet import lanes
from run_builders import mk_run
from scripted_run import library_permission


@pytest.fixture
def routine(api_client, make_routine):
    """(client, the routine's dir) of the one routine `apir`."""
    client, _ = api_client
    return client, make_routine(slug="apir")


def _patch(client, body: dict):
    return client.patch("/api/routines/apir", json=body)


def _applied(client, body: dict) -> list[str]:
    """The fields the PATCH says it applied; a refusal fails the test."""
    r = _patch(client, body)
    assert r.status_code == 200, r.text
    return sorted(r.json()["updated"])


def _library_rules(d, *slugs: str) -> None:
    home = d.parent.parent / "library" / "rules"
    home.mkdir(parents=True, exist_ok=True)
    for slug in slugs:
        (home / f"{slug}.md").write_text(
            f"---\ntags: [a, b, c]\n---\n# rule: {slug} — a principle\nbody\n", encoding="utf-8")


def test_a_schedule_is_merged_and_the_off_switch_is_the_top_level_key(routine):
    client, d = routine
    _applied(client, {"enabled": False, "schedule": {"cron": "0 9 * * 2"}})
    raw = routine_yaml(d)
    assert raw["enabled"] is False and "disabled" not in raw["schedule"]
    assert (raw["schedule"]["cron"], raw["schedule"]["tz"]) == ("0 9 * * 2", "Europe/Berlin")


def test_the_config_is_saved_while_a_run_is_going(routine):
    """The engine read its config at the start, and a bootstrap run waits for exactly these
    saves: its bindings and its grants."""
    client, d = routine
    mk_run(d, "20260708-090000", "running")
    _applied(client, {"enabled": False})
    assert routine_yaml(d)["enabled"] is False
    _applied(client, {"grants": {"secret:GMAIL_APP_PASSWORD": True}, "connections": {}})
    assert routine_yaml(d)["grants"] == {"secret:GMAIL_APP_PASSWORD": True}


def test_the_retention_and_the_roots_are_saved_and_read_back(routine):
    client, d = routine
    _applied(client, {"keep_runs": 5, "fs_read_roots": ["~/data", "  ~/more  "],
                      "fs_write_roots": ["~/out"],
                      "schedule": {"friendly": {"frequency": "daily", "time": "06:00"}}})
    raw = routine_yaml(d)
    assert raw["retention"]["keep_runs"] == 5
    assert (raw["fs_read_roots"], raw["fs_write_roots"]) == (["~/data", "~/more"], ["~/out"])
    assert raw["schedule"]["cron"] == "0 6 * * *"
    detail = client.get("/api/routines/apir").json()
    assert detail["keep_runs"] == 5 and "catchup" not in detail
    assert len(detail["fs_read_roots"]) == 2
    assert all(root.startswith("/") for root in detail["fs_read_roots"] + detail["fs_write_roots"])


@pytest.mark.parametrize(("body", "status", "named"), [
    ({"descriptoin": "typo"}, 422, "descriptoin"),
    ({"keep_runs": 0}, 400, "keep_runs"),
    ({"fs_read_roots": ["ok", ""]}, 400, "fs_read_roots"),
    ({"schedule": {"cron": "not a cron"}}, 422, "cron"),
    ({"schedule": {"tz": "Mars/Olympus"}}, 422, "Mars/Olympus"),
    ({"schedule": {"crn": "0 9 * * 1"}}, 422, "crn"),
    ({"schedule": {"friendly": "daily"}}, 422, "friendly"),
    ({"schedule": {"catchup": "skip"}}, 422, "catchup"),
    ({"schedule": {"disabled": "yes"}}, 422, "disabled"),
    ({"schedule": {"friendly": {"frequency": "hourly", "minute": None}}}, 400, "invalid schedule"),
    ({"budgets": {"max_wallclock_min": 90}}, 422, "max_wallclock_min"),
    ({"budgets": {"max_turns": "lots"}}, 422, "max_turns"),
    ({"rules": ["ghost"]}, 400, "ghost"),
    ({"capabilities": {"actions": "write_util"}}, 422, "actions"),
])
def test_what_the_loader_would_drop_is_refused_by_name(routine, body, status, named):
    """Written and answered as saved, the value would be gone at the next load: a scheduled
    routine turned manual, a ceiling that never moved."""
    client, d = routine
    before = (d / "routine.yaml").read_bytes()
    r = _patch(client, body)
    assert r.status_code == status, r.text
    assert named in r.text
    assert (d / "routine.yaml").read_bytes() == before


def test_a_raw_schedule_the_loader_accepts_is_saved(routine):
    client, d = routine
    assert _applied(client, {"schedule": {"cron": "0 9 * * 2", "tz": "UTC"}}) == ["schedule"]
    cfg = load_routine(d)[0]
    assert (cfg.cron, cfg.tz) == ("0 9 * * 2", "UTC")


def test_a_budget_is_saved_under_the_key_the_loader_reads(routine):
    client, d = routine
    assert _applied(client, {"budgets": {"max_wall_clock_min": 90}}) == ["budgets"]
    assert routine_yaml(d)["budgets"]["max_wall_clock_min"] == 90


@pytest.mark.parametrize("later", [{"pattern": "no-such-pattern"},
                                   {"schedule": {"cron": "not a cron"}}, {"keep_runs": 0}])
def test_a_refused_patch_lands_none_of_its_fields(routine, later):
    """The rules and the deliberation level have writers of their own, so one refused field may
    not find another already saved."""
    client, d = routine
    _library_rules(d, "alpha")
    before, level = (d / "routine.yaml").read_bytes(), load_routine(d)[0].deliberation
    other = next(lv for lv in DELIBERATION_LEVELS if lv != level)
    r = _patch(client, {"rules": ["alpha"], "deliberation": other, **later})
    assert r.status_code in (400, 422), r.text
    assert (d / "routine.yaml").read_bytes() == before
    assert load_routine(d)[0].deliberation == level


def test_the_answer_lists_every_field_that_was_applied(routine):
    """The Decisions page checks the patch it sent against this list, so a field missing from it
    reads as refused."""
    client, d = routine
    assert _applied(client, {"description": "real", "tags": ["media"],
                             "connections": {"google": "personal"}}) == [
        "connections", "description", "tags"]
    raw = routine_yaml(d)
    assert (raw["connections"], raw["tags"]) == ({"google": "personal"}, ["media"])
    [card] = client.get("/api/routines").json()
    assert card["tags"] == ["media"]


def test_a_routine_is_improved_unless_it_opts_out(routine):
    client, d = routine
    assert client.get("/api/routines/apir").json()["improve"] is True
    _applied(client, {"improve": False})
    assert routine_yaml(d)["improve"] is False
    assert client.get("/api/routines/apir").json()["improve"] is False


def test_the_rules_are_replaced_whole_and_stay_slugs(routine):
    """The library holds the one copy of a rule; neither its file nor its name is written into
    the routine's recipe."""
    client, d = routine
    _library_rules(d, "alpha", "beta")
    for wanted in (["alpha"], ["alpha", "beta"], []):
        assert _applied(client, {"rules": wanted}) == ["rules"]
        assert client.get("/api/routines/apir").json()["rules"] == wanted
    assert not (d / "rules").exists()
    assert "alpha" not in (d / "main.md").read_text(encoding="utf-8")


def test_the_capabilities_are_floored_to_what_the_held_permissions_cover(routine):
    """The two layers are resolved in one place, so a patch cannot grant what no held document
    explains; a document this library lacks is dropped."""
    client, d = routine
    server = client.app.state.server
    library_permission(server, "messaging-discord", "requires:\n  utils: [discord]")
    library_permission(server, "scheduling", "requires:\n  actions: [schedule_run]")
    updated = _applied(client, {"permissions": ["scheduling", "ghost"],
                                "capabilities": {"confirm": "creations"}})
    assert set(updated) >= {"permissions", "capabilities"}
    raw = routine_yaml(d)
    assert raw["permissions"] == ["scheduling"]
    assert (raw["capabilities"]["actions"], raw["capabilities"]["utils"]) == (["schedule_run"], [])
    assert raw["capabilities"]["confirm"] == "creations"
    _applied(client, {"capabilities": {"utils": ["discord"]}})
    raw = routine_yaml(d)
    assert (raw["permissions"], raw["capabilities"]["utils"]) == (["scheduling"], [])


def test_deleting_a_util_is_covered_by_its_own_permission_alone(routine):
    """The canonical source covers the action even where the library's copy of the document does
    not list it yet; authoring utils does not include deleting them."""
    client, d = routine
    server = client.app.state.server
    library_permission(server, "util-authoring", "requires:\n  actions: [write_util]")
    library_permission(server, "util-removal", "requires:\n  actions: []")
    both = {"actions": ["write_util", "remove_util"]}
    for held, covered in ((["util-authoring", "util-removal"], {"write_util", "remove_util"}),
                          (["util-authoring"], {"write_util"}), ([], set())):
        _applied(client, {"permissions": held, "capabilities": both})
        assert set(routine_yaml(d)["capabilities"]["actions"]) == covered, held


def test_a_model_that_cannot_run_a_turn_is_refused(routine):
    """Accepted, the next scheduled run would die on its first completion."""
    client, _ = routine
    tiny_window_model(client.app.state.server)
    r = _patch(client, {"models": {"main": "tiny"}})
    assert r.status_code == 400
    assert "cannot run a single turn" in r.text


def test_a_permissions_save_reaches_the_live_run_and_the_scheduler(routine, monkeypatch):
    """Without the signal a run would finish under the documents it no longer holds."""
    client, d = routine
    library_permission(client.app.state.server, "scheduling",
                       "requires:\n  actions: [schedule_run]")
    run = mk_run(d, "20260922-100000", "running")
    rescans = []
    monkeypatch.setattr(client.app.state.scheduler, "rescan", lambda: rescans.append(1))
    _applied(client, {"permissions": ["scheduling"], "capabilities": {}})
    assert routine_yaml(d)["permissions"] == ["scheduling"]
    assert rescans
    signal = read_json(run / "control.json")["config_change"]
    assert set(signal["fields"]) == {"permissions", "capabilities"}


def test_an_archived_routine_leaves_its_lane(routine):
    """A member with no routine behind it halts the lane at its next fire, and every member
    after it silently stops firing."""
    client, d = routine
    home = d.parent
    lane = lanes.create(home, name="Morning", members=[{"slug": "apir"}], cron="0 7 * * *",
                        tz="UTC")
    r = client.post("/api/routines/apir/archive")
    assert r.status_code == 200, r.text
    assert r.json()["lanes_left"] == [lane["id"]]
    assert lanes.member_slugs(lanes.get(home, lane["id"])) == []
