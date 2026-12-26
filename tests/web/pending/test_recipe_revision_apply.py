"""Applying, editing and refusing a run's proposed recipe revision."""

from __future__ import annotations

import pytest

from rsched.core.paths import read_json
from rsched.engine.finish import recipeproposal
from rsched.messages import pending
from run_builders import mk_run
from servers import authed_client, make_test_server


def _queued(srv, slug: str, ts: str, lines: list[str]) -> dict:
    return pending.queue(srv, kind=recipeproposal.KIND, routine=slug,
                         run_id=f"{slug}:{ts}", fields={"lines": lines, "run_id": f"{slug}:{ts}"},
                         summary="proposes a revision to its own recipe")


@pytest.fixture
def web(tmp_path, make_routine):
    make_routine(slug="rev")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


def test_approving_resumes_the_proposing_run_with_its_recipe_writable(web, monkeypatch):
    """The proposal is prose whose reasoning is in the run's transcript, so approving arms the
    one unlock there is and lets that run make the edit."""
    from rsched.runs.revise import REVISE_MARKER

    c, tmp = web
    run_dir = mk_run(tmp / "routines" / "rev", "20260709-120000", "finished")
    rec = _queued(c.app.state.server, "rev", "20260709-120000",
                  ["stages/scan.md — read the cursor first"])
    resumed: dict = {}

    async def fake_resume(cfg, ts=None, *, reason=""):
        resumed.update(slug=cfg.slug, ts=ts, reason=reason)
        return f"{cfg.slug}:{ts}"

    monkeypatch.setattr(c.app.state.runner, "resume_terminal", fake_resume)
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 200, r.text
    assert resumed == {"slug": "rev", "ts": "20260709-120000", "reason": "converse"}
    # the unlock the resumed leg reads at init, carrying the run's OWN words as the go-ahead
    marker = read_json(run_dir / REVISE_MARKER)
    instruction = marker["instruction"]
    assert "stages/scan.md — read the cursor first" in instruction
    assert "writable to you on THIS leg only" in instruction
    # …as a NARROW leg (engine/finish/reviseleg.py): the operator approved an edit, not another run,
    # and the words say so — edit, read back once, finish, with nothing owed
    assert marker["leg"] == "edit"
    assert "read each changed file back ONCE" in instruction
    assert "no accounting" in instruction
    # …and it rides a LIVE via, or a resumed leg's boot would never drain it
    msgs = [read_json(p) for p in (tmp / "routines" / "rev" / "inbox").glob("msg-*.json")]
    assert [m["via"] for m in msgs] == ["web-converse"]
    # the card STAYS until that leg authors a finish (runs/revise.py): a leg can die on
    # its first model call, and the approved lines live nowhere else
    assert [row["id"] for row in pending.load_all(tmp / "routines")] == [rec["id"]]
    from rsched.runs import revise
    assert revise.approved_lines(run_dir) == ["stages/scan.md — read the cursor first"]


def test_a_resume_that_cannot_happen_leaves_no_unlock_behind(web, monkeypatch):
    """The marker unlocks the NEXT leg of the run dir, whatever starts it: left behind, it would
    hand a plain reply a recipe write nobody approved for it."""
    from rsched.runs.revise import REVISE_MARKER

    c, tmp = web
    run_dir = mk_run(tmp / "routines" / "rev", "20260709-130000", "finished")
    rec = _queued(c.app.state.server, "rev", "20260709-130000", ["main.md — x"])

    async def refuse(cfg, ts=None, *, reason=""):
        return None

    monkeypatch.setattr(c.app.state.runner, "resume_terminal", refuse)
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 409
    assert not (run_dir / REVISE_MARKER).exists()
    assert len(pending.load_all(tmp / "routines")) == 1       # still the operator's to decide


def test_a_resume_that_raises_leaves_neither_unlock_nor_message(web, monkeypatch):
    """An error is no approval either: the marker, the arming record and the queued instruction
    all go, and the card stands."""
    from rsched.runs import revise

    c, tmp = web
    run_dir = mk_run(tmp / "routines" / "rev", "20260709-130000", "finished")
    rec = _queued(c.app.state.server, "rev", "20260709-130000", ["main.md — x"])

    async def raises(cfg, ts=None, *, reason=""):
        assert (run_dir / revise.REVISE_MARKER).exists()
        raise OSError("no space left on device")

    monkeypatch.setattr(c.app.state.runner, "resume_terminal", raises)
    with pytest.raises(OSError, match="no space"):
        c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert not (run_dir / revise.REVISE_MARKER).exists()
    assert not revise.armed(run_dir)
    assert not list((tmp / "routines" / "rev" / "inbox").glob("msg-*.json"))
    assert len(pending.load_all(tmp / "routines")) == 1


def test_a_proposal_whose_run_is_gone_says_so_instead_of_resuming_nothing(web):
    """Retention prunes runs and a proposal outlives its own. Without the transcript there is no
    reasoning to resume."""
    c, _tmp = web
    rec = _queued(c.app.state.server, "rev", "20200101-000000", ["main.md — x"])
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 409 and "no longer on disk" in r.json()["detail"]


def test_a_live_run_cannot_be_unlocked(web):
    c, tmp = web
    mk_run(tmp / "routines" / "rev", "20260709-140000", "running")
    rec = _queued(c.app.state.server, "rev", "20260709-140000", ["main.md — x"])
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 409 and "FINISHED run" in r.json()["detail"]


def test_the_route_refuses_a_proposal_of_another_kind(web):
    c, _tmp = web
    rec = pending.queue(c.app.state.server, kind="goal-reached", routine="rev", run_id="rev:1",
                        fields={"outcomes": []}, summary="finish line reached")
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 400 and "not a recipe revision" in r.json()["detail"]


def test_discarding_tells_the_proposing_routine(web):
    """Its next run must not propose the same revision as though nothing had been decided."""
    c, tmp = web
    rec = _queued(c.app.state.server, "rev", "20260709-150000", ["main.md — x"])
    r = c.post(f"/api/pending-creations/{rec['id']}/discard",
               json={"reason": "the step is deliberate"})
    assert r.status_code == 200, r.text
    assert r.json()["notified"] is True
    msg = next((tmp / "routines" / "rev" / "inbox").glob("msg-pending-*.json"))
    assert "the step is deliberate" in read_json(msg)["text"]


def test_a_queued_proposal_shows_on_the_decisions_page_read_model(web):
    """The one surface the operator reads: the proposals band (`decisions/catalog.open_proposals`),
    which the header badge and the push sender count too."""
    c, tmp = web
    mk_run(tmp / "routines" / "rev", "20260709-160000", "finished")
    _queued(c.app.state.server, "rev", "20260709-160000", ["main.md — tighten step 2"])
    rows = c.get("/api/pending-creations").json()
    assert [row["kind"] for row in rows] == [recipeproposal.KIND]
    assert rows[0]["fields"]["lines"] == ["main.md — tighten step 2"]


async def _resumed(cfg, ts=None, *, reason=""):
    return f"{cfg.slug}:{ts}"


def test_the_operators_edited_lines_replace_the_runs_own(web, monkeypatch):
    """The leg is told to implement the operator's wording and that it IS the operator's, or it
    could not notice where the two differ."""
    from rsched.runs.revise import REVISE_MARKER

    c, tmp = web
    run_dir = mk_run(tmp / "routines" / "rev", "20260709-170000", "finished")
    rec = _queued(c.app.state.server, "rev", "20260709-170000", ["main.md — tighten step 2"])
    monkeypatch.setattr(c.app.state.runner, "resume_terminal", _resumed)
    r = c.post(f"/api/pending-creations/{rec['id']}/revise",
               json={"lines": ["main.md — delete step 2 entirely", "   "]})
    assert r.status_code == 200, r.text
    assert r.json()["lines"] == ["main.md — delete step 2 entirely"]   # blank lines dropped
    assert r.json()["edited"] is True
    instruction = read_json(run_dir / REVISE_MARKER)["instruction"]
    assert "main.md — delete step 2 entirely" in instruction
    assert "tighten step 2" not in instruction          # his version replaces it, not joins it
    assert "THE LINES BELOW ARE HIS" in instruction     # …and is not passed off as the run's
    assert "writable to you on THIS leg only" in instruction
    msg = next((tmp / "routines" / "rev" / "inbox").glob("msg-*.json"))
    assert "delete step 2 entirely" in read_json(msg)["text"]


def test_edited_lines_are_capped_at_max_lines_server_side(web, monkeypatch):
    """The rewrite is held to the proposal's own ceiling where the lines are read, whatever the
    client allowed."""
    from rsched.runs.revise import REVISE_MARKER

    c, tmp = web
    run_dir = mk_run(tmp / "routines" / "rev", "20260709-171000", "finished")
    rec = _queued(c.app.state.server, "rev", "20260709-171000", ["main.md — x"])
    monkeypatch.setattr(c.app.state.runner, "resume_terminal", _resumed)
    over = [f"main.md — change {i}" for i in range(recipeproposal.MAX_LINES + 3)]
    r = c.post(f"/api/pending-creations/{rec['id']}/revise", json={"lines": over})
    assert r.status_code == 200, r.text
    assert r.json()["lines"] == over[:recipeproposal.MAX_LINES]
    instruction = read_json(run_dir / REVISE_MARKER)["instruction"]
    assert over[recipeproposal.MAX_LINES] not in instruction


def test_an_empty_edit_is_refused_instead_of_applying_the_runs_words(web):
    """Clearing the box is not a request for the wording that was deleted."""
    c, tmp = web
    mk_run(tmp / "routines" / "rev", "20260709-172000", "finished")
    rec = _queued(c.app.state.server, "rev", "20260709-172000", ["main.md — x"])
    r = c.post(f"/api/pending-creations/{rec['id']}/revise", json={"lines": ["  ", ""]})
    assert r.status_code == 400 and "empty" in r.json()["detail"]
    assert len(pending.load_all(tmp / "routines")) == 1       # still the operator's to decide


# The row the card renders from carries the proposing run's state and the refusal itself, so a
# click that can only be refused is never offered.


def test_a_live_proposing_runs_row_carries_the_refusal_the_route_would_raise(web):
    c, tmp = web
    mk_run(tmp / "routines" / "rev", "20260709-180000", "running")
    rec = _queued(c.app.state.server, "rev", "20260709-180000", ["main.md — x"])
    [row] = c.get("/api/pending-creations").json()
    assert row["run_state"] == "running"
    # the SAME sentence the route answers — one predicate, so the card cannot drift from the
    # server's own terminal-state list (`registry.TERMINAL_STATES`)
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 409
    assert row["revise_blocked"] == r.json()["detail"]
    assert "FINISHED run" in row["revise_blocked"]


def test_a_finished_proposing_runs_row_carries_no_refusal(web):
    c, tmp = web
    mk_run(tmp / "routines" / "rev", "20260709-181000", "finished")
    _queued(c.app.state.server, "rev", "20260709-181000", ["main.md — x"])
    [row] = c.get("/api/pending-creations").json()
    assert row["run_state"] == "finished"
    assert row["revise_blocked"] == ""


def test_a_pruned_run_dir_is_a_refusal_the_card_can_read_too(web):
    """An apply button that can only answer 409 is no more use for a pruned run than for a live
    one."""
    c, _tmp = web
    rec = _queued(c.app.state.server, "rev", "20200101-000000", ["main.md — x"])
    [row] = c.get("/api/pending-creations").json()
    assert row["run_state"] == ""
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 409
    assert row["revise_blocked"] == r.json()["detail"]
    assert "no longer on disk" in row["revise_blocked"]


def test_the_refusal_is_re_read_per_request_not_served_from_the_proposal_memo(web):
    """The proposals are memoized on the QUEUE directory, which does not move when a run
    finishes, so a state read inside that memo would say running for good."""
    c, tmp = web
    mk_run(tmp / "routines" / "rev", "20260709-182000", "running")
    _queued(c.app.state.server, "rev", "20260709-182000", ["main.md — x"])
    assert "FINISHED run" in c.get("/api/pending-creations").json()[0]["revise_blocked"]
    mk_run(tmp / "routines" / "rev", "20260709-182000", "finished")   # the run ends; queue same
    [row] = c.get("/api/pending-creations").json()
    assert row["run_state"] == "finished" and row["revise_blocked"] == ""


def test_a_run_the_daemon_still_holds_active_is_a_refusal_the_card_reads(web):
    """The engine writes a terminal status BEFORE its process winds down. In that window the
    resume is refused, so the card reads the daemon's active map, not the status alone."""
    from rsched.daemon.active_runs import ActiveRun

    c, tmp = web
    ts = "20260709-190000"
    run_dir = mk_run(tmp / "routines" / "rev", ts, "finished")
    rec = _queued(c.app.state.server, "rev", ts, ["main.md — x"])
    c.app.state.runner.active["routines", "rev"] = ActiveRun(
        slug="rev", run_id=f"rev:{ts}", run_ts=ts, run_dir=run_dir)
    [row] = c.get("/api/pending-creations").json()
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 409
    assert row["revise_blocked"] == r.json()["detail"]      # one predicate, card and route
    assert "still winding down" in row["revise_blocked"]
    # worded to read true under the card's own lead, which is chosen on a truthy `run_state`
    # and would otherwise say "unlocks when the run finishes" over a finished run
    assert "has finished but" not in row["revise_blocked"]


def test_a_refused_resume_withdraws_the_approval_message_it_filed(web, monkeypatch):
    """Left in the inbox, the approval would wake the run as an ordinary leg told its recipe is
    writable, with no unlock behind the words."""
    c, tmp = web
    run_dir = mk_run(tmp / "routines" / "rev", "20260709-191000", "finished")
    rec = _queued(c.app.state.server, "rev", "20260709-191000", ["main.md — x"])

    async def refuse(cfg, ts=None, *, reason=""):
        return None

    monkeypatch.setattr(c.app.state.runner, "resume_terminal", refuse)
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 409
    assert list((tmp / "routines" / "rev" / "inbox").glob("msg-*.json")) == []
    from rsched.runs import revise
    assert revise.arms_spent(run_dir) == 0      # the attempt is given back too


def test_other_kinds_are_served_unchanged(web):
    """No other card should have to ignore fields only this one reads."""
    c, _tmp = web
    pending.queue(c.app.state.server, kind="goal-reached", routine="rev", run_id="rev:1",
                  fields={"outcomes": []}, summary="finish line reached")
    [row] = c.get("/api/pending-creations").json()
    assert "revise_blocked" not in row and "run_state" not in row
