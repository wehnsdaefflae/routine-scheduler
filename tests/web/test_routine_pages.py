"""What a routine's card and its page read: the last runs, the spend, the open decisions, the
recipe, the phases and the messages, each as the console renders it.
"""

from __future__ import annotations

import pytest

from decision_builders import pending_question
from helpers import write_usage_stream
from rsched.core.paths import atomic_write_json
from rsched.fleet import lanes
from rsched.messages.reports import ledger
from rsched.permissions.capabilities import CAPABILITY_ACTIONS
from run_builders import mk_run

USAGE = {"in": 10, "out": 4, "cost": 0.0123}


@pytest.fixture
def page(api_client, make_routine):
    """(client, the routine's dir) of the one routine `apir`."""
    client, _ = api_client
    return client, make_routine(slug="apir")


def _card(client) -> dict:
    [card] = client.get("/api/routines").json()
    return card


def _detail(client) -> dict:
    return client.get("/api/routines/apir").json()


def test_a_card_carries_the_schedule_and_the_last_run(page):
    """The dashboard sorts and filters on these."""
    client, d = page
    mk_run(d, "20260707-070000", "finished", turn=2, usage=USAGE, elapsed_s=95)
    card = _card(client)
    assert (card["slug"], card["cron"]) == ("apir", "0 7 * * 1")
    last = card["last_run"]
    assert (last["turns"], last["elapsed_s"], last["usage"]) == (2, 95, USAGE)


def test_the_page_carries_the_permissions_and_the_vocabulary_it_may_offer(page):
    """The loader drops an action it does not know from `capabilities.actions`, so offering one
    would be a box the next load takes back."""
    client, d = page
    mk_run(d, "20260707-070000", "finished")
    detail = _detail(client)
    assert detail["workflow_ref"]["slug"] == "test-flow"
    assert all("requires" in p and "active" in p for p in detail["permissions"])
    assert set(detail["capabilities"]["active"]) == {
        "actions", "utils", "confirm", "rule_confirm", "remind_confirm", "runs", "reminders",
        "jobs", "config_confirm"}
    offered = detail["capabilities"]["vocabulary"]["actions"]
    assert offered == list(CAPABILITY_ACTIONS)
    assert "detach" not in offered
    assert detail["runs"][0]["state"] == "finished"
    assert client.get("/api/routines/nope").status_code == 404


def test_the_heartbeat_strip_is_the_last_runs_newest_first_with_their_outcome(page):
    """A partial finish reads state=finished, so only `outcome` can keep it amber. `volume` counts
    every token class, and a run at no recorded price has no `notional`."""
    client, d = page
    stats = {"turn": 2, "usage": USAGE, "elapsed_s": 95}
    for day, state, outcome in ((1, "finished", None), (2, "finished", "partial"),
                                (3, "failed", None), (4, "aborted", None)):
        mk_run(d, f"2026070{day}-070000", state, outcome=outcome, **stats)
    strip = _card(client)["recent_runs"]
    assert [(r["ts"][7], r["state"], r["outcome"]) for r in strip] == [
        ("4", "aborted", None), ("3", "failed", None), ("2", "finished", "partial"),
        ("1", "finished", None)]
    assert strip[0] == {"run_id": "apir:20260704-070000", "ts": "20260704-070000",
                        "state": "aborted", "outcome": None, "turns": 2, "volume": 14,
                        "notional": None, "cost": 0.0123, "elapsed_s": 95}


def test_the_spend_line_compares_this_month_with_the_last(page):
    client, d = page
    write_usage_stream(d.parent, [
        {"ts": f"2026-{month}-10T08:00:00+00:00", "routine": "apir", "depth": 0, "tokens": tokens,
         "cost": cost, "referrals": referrals}
        for month, tokens, cost, referrals in (("06", 900, 0.9, 2), ("07", 2000, 2.0, 1))])
    spend = _card(client)["spend"]
    assert spend["month"] == "2026-07"
    assert (spend["current"]["tokens"], spend["prev"]["cost"]) == (2000, 0.9)
    detail = _detail(client)
    assert detail["spend"]["current"]["cost"] == 2.0
    assert (detail["spend"]["current"]["referrals"], detail["referrals_total"]) == (1, 3)


def test_a_card_flags_a_backlog_of_open_decisions(page):
    client, d = page
    for n in range(5):
        pending_question(d, f"q-{n}")
    assert (_card(client)["open_questions"], _card(client)["decision_backlog"]) == (5, False)
    pending_question(d, "q-5")
    assert (_card(client)["open_questions"], _card(client)["decision_backlog"]) == (6, True)


def test_a_snoozed_question_is_not_counted_on_the_card(page):
    """The Decisions badge leaves it out, and the two may not disagree."""
    client, d = page
    pending_question(d, "q-live")
    pending_question(d, "q-snoozed", snoozed_until="2099-01-01T00:00:00+00:00")
    assert _card(client)["open_questions"] == 1


def test_only_a_scheduled_lane_locks_the_schedule_of_its_member(page):
    """An unscheduled lane changes nothing about when its members fire."""
    client, d = page
    assert _detail(client)["lane_managed"] is None
    lane = lanes.create(d.parent, name="Morning", members=[{"slug": "apir"}])
    assert _detail(client)["lane_managed"] is None
    lanes.update(d.parent, lane["id"], cron="0 7 * * *", tz="UTC")
    assert _detail(client)["lane_managed"] == {"id": lane["id"], "name": "Morning"}


def test_the_origin_pattern_says_whether_this_library_holds_it(page):
    """Provenance is a claim of the routine's own file; the page may not link to nothing."""
    client, d = page
    ref = _detail(client)["workflow_ref"]
    assert ref["in_library"] is False
    workflows = d.parent.parent / "library" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    (workflows / f"{ref['slug']}.py").write_text("META = {}\n")
    assert _detail(client)["workflow_ref"]["in_library"] is True


def test_the_phases_are_the_stages_in_the_order_the_recipe_names_them(page):
    """The current one is the stage module the latest run read last."""
    client, d = page
    (d / "stages").mkdir(exist_ok=True)
    (d / "stages" / "write.md").write_text("# Step: emit\n", encoding="utf-8")
    (d / "stages" / "gather.md").write_text("collect things\n", encoding="utf-8")
    (d / "main.md").write_text(
        "## Run flow\n1. `stages/gather.md` — collect.\n2. `stages/write.md` — emit.\n",
        encoding="utf-8")
    run = d / "runs" / "20991231-070000"
    run.mkdir(parents=True)
    atomic_write_json(run / "status.json", {"phase": "gather"})
    graph = client.get("/api/routines/apir/phasegraph").json()
    assert [s["name"] for s in graph["phases"]] == ["gather", "write"]
    assert graph["phases"][1]["desc"] == "Step: emit"
    assert graph["current"] == "gather"


def test_the_recipe_is_served_as_its_files_with_their_outlines(page):
    client, d = page
    (d / "stages").mkdir(exist_ok=True)
    (d / "main.md").write_text(
        "## Run flow\n1. **gather** — g.\n2. **write** — w.\n\n## Done\n- x\n", encoding="utf-8")
    (d / "stages" / "write.md").write_text("## Steps\n", encoding="utf-8")
    (d / "stages" / "gather.md").write_text("text\n", encoding="utf-8")
    recipe = client.get("/api/routines/apir/recipe").json()
    assert recipe["main"]["path"] == "main.md"
    assert [h["text"] for h in recipe["main"]["outline"]] == ["Run flow", "Done"]
    assert [s["name"] for s in recipe["stages"]] == ["gather", "write"]


def test_the_messages_are_sorted_by_who_has_read_them(page):
    """Waiting here, waiting elsewhere, read here, read elsewhere: only the first can be edited."""
    client, d = page
    home = d.parent
    atomic_write_json(d / "inbox" / "msg-1.json",
                      {"text": "waiting msg", "ts": "2026-08-12T08:00:00", "source": "web"})
    consumed = d / "runs" / "20260101-000000" / "consumed"
    consumed.mkdir(parents=True)
    atomic_write_json(consumed / "msg-0.json", {"text": "old msg", "ts": "2025-12-31T00:00:00"})
    other = home / "other"
    (other / "inbox").mkdir(parents=True)
    ids = [ledger.file_report(home, routine="apir", run_id="apir:1", title=title, detail="d",
                              target="other", target_dir=other)[1]
           for title in ("pending hand-off", "picked-up hand-off")]
    ledger.stamp_delivered(home, [{"report": ids[1]}], run_id="other:2")

    folders = client.get("/api/routines/apir/messages").json()
    assert [(m["text"], m["editable"]) for m in folders["inbox"]] == [("waiting msg", True)]
    assert [(m["text"], m["editable"], m["run_ts"]) for m in folders["read"]] == [
        ("old msg", False, "20260101-000000")]
    assert [m["title"] for m in folders["outbox"]] == ["pending hand-off"]
    assert [(m["title"], m["delivered"]["run_id"]) for m in folders["received"]] == [
        ("picked-up hand-off", "other:2")]
