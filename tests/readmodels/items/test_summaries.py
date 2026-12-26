"""What each routine last told the operator is an item too: its newest finish summary, unread until he
dismisses it, and unread again with the next one."""

from __future__ import annotations

from helpers import tmp_server
from rsched.core.paths import atomic_write_json, read_json
from rsched.readmodels.items import summaries
from rsched.runs import registry
from run_builders import hammer, mk_run

TS = "20260905-090000"


def _run(routine_dir, ts, *, summary="", state="finished", outcome="ok"):
    return mk_run(routine_dir, ts, state, outcome=outcome, usage={"in": 10, "out": 4},
                  started=ts, updated="2026-09-05T09:00:00+00:00", summary=summary)


def test_one_row_per_routine_carrying_the_newest_run_with_a_summary(tmp_path, make_routine):
    """A run still going has said nothing yet. The run's id is the row's."""
    server = tmp_server(tmp_path)
    d = make_routine(slug="talker")
    _run(d, "20260905-070000", summary="the older one")
    _run(d, "20260905-080000", summary="what it last told you")
    _run(d, "20260905-090000", state="running", summary="")

    rows = summaries.build(server)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == "talker:20260905-080000"
    assert row["type"] == "summary" and row["status"] == "open"
    assert row["detail"] == "what it last told you"
    assert row["origin"]["routine"] == "talker"


def test_the_list_is_newest_first_by_instant_whatever_form_the_stamp_takes(tmp_path,
                                                                           make_routine):
    """A run that died before its first status is dated by its folder's name, whose text sorts above
    every other stamp."""
    server = tmp_server(tmp_path)
    stale = make_routine(slug="stale")
    (stale / "runs" / "20260101-000000").mkdir(parents=True)
    _run(make_routine(slug="fresh"), "20260905-080000", summary="said this week")
    assert [r["origin"]["routine"] for r in summaries.build(server)] == ["fresh", "stale"]


def test_a_routine_that_never_ran_has_nothing_to_say(tmp_path, make_routine):
    """It has no row."""
    server = tmp_server(tmp_path)
    make_routine(slug="quiet")
    assert summaries.build(server) == []


def test_a_newer_run_makes_a_read_summary_unread(tmp_path, make_routine):
    """What is kept is the newest run that was read, so nothing has to go back and clear it; and it
    can be taken back."""
    server = tmp_server(tmp_path)
    d = make_routine(slug="talker")
    _run(d, "20260905-080000", summary="first")

    summaries.mark_read(server.routines_home, "talker:20260905-080000", read=True)
    assert summaries.build(server)[0]["status"] == "settled"

    _run(d, "20260905-090000", summary="second")
    row = summaries.build(server)[0]
    assert row["id"] == "talker:20260905-090000" and row["status"] == "open"

    summaries.mark_read(server.routines_home, row["id"], read=False)
    assert summaries.build(server)[0]["status"] == "open"


def test_all_can_be_marked_read_at_once(tmp_path, make_routine):
    """And it says how many were not yet."""
    server = tmp_server(tmp_path)
    for slug in ("a", "b", "c"):
        _run(make_routine(slug=slug), "20260905-080000", summary=f"{slug} says hi")
    assert summaries.mark_all_read(server) == 3
    assert {r["status"] for r in summaries.build(server)} == {"settled"}
    assert summaries.mark_all_read(server) == 0


def test_the_route_serves_the_summaries_beside_the_items(api_client, make_routine):
    """Unread reads as open and read as settled, so the page's one status filter serves both."""
    c, _tmp = api_client
    d = make_routine(slug="talker")
    _run(d, "20260905-080000", summary="the report is published")

    got = c.get("/api/items?type=summary").json()
    ids = [i["id"] for i in got["items"]]
    assert ids == ["talker:20260905-080000"]
    assert got["counts"]["type"]["summary"] == 1
    assert c.get("/api/items?type=summary&status=open,in_progress").json()["total"] == 1

    r = c.post("/api/items/talker:20260905-080000/read", json={"read": True})
    assert r.status_code == 200 and r.json()["routine"] == "talker"
    assert c.get("/api/items?type=summary&status=open,in_progress").json()["total"] == 0
    assert c.get("/api/items?type=summary&status=settled").json()["total"] == 1


def test_a_maintenance_item_cannot_be_marked_read(api_client, make_routine):
    """It is settled by the work and not by being looked at."""
    c, _tmp = api_client
    make_routine(slug="talker")
    assert c.post("/api/items/F123/read", json={"read": True}).status_code == 400


def test_summaries_are_served_without_a_maintenance_ledger(api_client, make_routine):
    """Its routines still tell things."""
    c, _tmp = api_client
    _run(make_routine(slug="talker"), "20260905-080000", summary="hello")
    got = c.get("/api/items").json()
    assert got["exists"] is False
    assert [i["id"] for i in got["items"]] == ["talker:20260905-080000"]


def test_marks_made_at_once_all_land(tmp_path):
    """They share one file, and each written from its own reading would undo another."""
    home = tmp_path / "routines"
    for _ in range(10):
        summaries.read_marker_path(home).unlink(missing_ok=True)
        assert hammer(lambda tag: summaries.mark_read(
            home, f"r{tag}:20260905-080000", read=True)) == []
        assert len(summaries._read_map(home)) == 6


def test_a_summary_and_a_routine_card_carry_what_the_run_produced(api_client, make_routine):
    """And an empty list when it was nothing."""
    c, _tmp = api_client
    d = make_routine(slug="maker")
    run = _run(d, TS, summary="the digest is written")
    rows = [{"path": "artifacts/digest.md", "size": 1400, "kind": "artifact"}]
    atomic_write_json(run / "status.json", {**read_json(run / "status.json"), "deliverables": rows})
    _run(make_routine(slug="idle"), TS, summary="nothing to write today")

    items = {i["id"]: i for i in c.get("/api/items?type=summary").json()["items"]}
    assert items[f"maker:{TS}"]["deliverables"] == rows
    assert items[f"idle:{TS}"]["deliverables"] == []
    cards = {r["slug"]: r for r in c.get("/api/routines").json()}
    assert cards["maker"]["last_run"]["deliverables"] == rows
    assert cards["idle"]["last_run"]["deliverables"] == []


def test_a_routines_runs_are_read_only_to_the_first_that_says_something(tmp_path, make_routine,
                                                                       monkeypatch):
    """Reading a run reads its prose. One without any summary is still dated by its newest run, which
    only the whole walk can tell."""
    talks, silent = make_routine(slug="talks"), make_routine(slug="silent")
    for hour, state, said in ((6, "finished", "the older one"), (7, "finished", "the last word"),
                              (8, "running", "")):
        _run(talks, f"20260905-0{hour}0000", state=state, summary=said)
    for hour in (6, 8):
        _run(silent, f"20260905-0{hour}0000", state="failed")
    reads: list[str] = []
    real = registry._read_run_fresh
    monkeypatch.setattr(registry, "_read_run_fresh",
                        lambda d, slug: reads.append(f"{slug}:{d.name}") or real(d, slug))
    registry._run_memo.clear()
    rows = {r["origin"]["routine"]: r["id"] for r in summaries.build(tmp_server(tmp_path))}
    assert rows == {"talks": "talks:20260905-070000", "silent": "silent:20260905-080000"}
    assert sorted(r for r in reads if r.startswith("talks")) == [
        "talks:20260905-070000", "talks:20260905-080000"]
