"""D200, the operator's half: APPLYING a run's proposed recipe revision."""

from __future__ import annotations

from pathlib import Path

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
    """The apply is NOT a web-side recipe write: the proposal is prose a run reasoned about its
    own recipe, and the reasoning is in that run's transcript. So approving arms the unlock that
    already exists and lets the run make the edit (one unlock path, not a second one)."""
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
    """The marker is a ONE-SHOT unlock the next leg of the run dir reads, whatever starts it.
    Left behind by a resume that was refused, it would hand a later plain converse recipe write
    it never presented for — the failure web/runs/messages already guards against."""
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
    """Retention prunes runs and a proposal outlives the run that made it. With no transcript
    there is no reasoning to resume, so the card says to apply it from the routine's own editor
    rather than silently opening a leg that has lost its context."""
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
    """The ordinary discard path: the routine learns its revision was not wanted, so its next
    run does not simply propose it again as though nothing had been decided."""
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


def test_the_card_has_its_own_band_rather_than_the_generic_create_it_row():
    """A kind with no band of its own in `pending.js` is drawn as a queued creation, with a
    "create it" button that can only 400. The card lives in
    `static/views/decisions/recipe-card.js`."""
    root = Path(__file__).resolve().parents[3] / "static" / "views" / "decisions"
    card = (root / "recipe-card.js").read_text(encoding="utf-8")
    assert f'export const RECIPE = "{recipeproposal.KIND}"' in card
    assert "/revise" in card and "apply it" in card
    band = (root / "pending.js").read_text(encoding="utf-8")
    assert "kind: RECIPE" in band and "card: recipeCard" in band


async def _resumed(cfg, ts=None, *, reason=""):
    return f"{cfg.slug}:{ts}"


def test_the_operators_edited_lines_replace_the_runs_own(web, monkeypatch):
    """F790, the operator's half of "edit the proposed revision": the card may post HIS wording,
    and that is what the resumed leg is told to implement — the proposal is prose, so rewording
    it is the whole of editing it. The one thing that must not happen is the leg reading his
    words as its own: it would have no way to notice where the two differ, and would defend a
    sentence it never wrote.
    """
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
    """A client-side cap is not a cap. The proposal's own ceiling is `recipeproposal.MAX_LINES`,
    so the operator's rewrite is held to the same one where the lines are read.
    """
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
    """An operator who cleared the box did not ask for the run's original wording — answering a
    blank edit with the very lines he deleted would resume the leg on text he rejected.
    """
    c, tmp = web
    mk_run(tmp / "routines" / "rev", "20260709-172000", "finished")
    rec = _queued(c.app.state.server, "rev", "20260709-172000", ["main.md — x"])
    r = c.post(f"/api/pending-creations/{rec['id']}/revise", json={"lines": ["  ", ""]})
    assert r.status_code == 400 and "empty" in r.json()["detail"]
    assert len(pending.load_all(tmp / "routines")) == 1       # still the operator's to decide


# ---- F885: the card is told what the route would refuse -------------------------------------
# The operator clicked `apply it` on a live run at 09:22:33, read "…is running again — recipe
# editing unlocks on a FINISHED run", waited 93 s, clicked again and got the identical refusal.
# Those two toasts were the ONLY two error events in 2 998 trace rows over two days, on a
# control he had clicked 13 times in the window. The row the card renders from carries the
# proposing run's state and the refusal itself, so the click is never offered.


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
    """Retention prunes runs and a proposal outlives the run that made it — the other 409 the
    route raises, and the operator has no more use for an `apply it` button for it than for a
    live run's."""
    c, _tmp = web
    rec = _queued(c.app.state.server, "rev", "20200101-000000", ["main.md — x"])
    [row] = c.get("/api/pending-creations").json()
    assert row["run_state"] == ""
    r = c.post(f"/api/pending-creations/{rec['id']}/revise")
    assert r.status_code == 409
    assert row["revise_blocked"] == r.json()["detail"]
    assert "no longer on disk" in row["revise_blocked"]


def test_the_refusal_is_re_read_per_request_not_served_from_the_proposal_memo(web):
    """`decisions/catalog.open_proposals` is memoized on the QUEUE directory, and that directory
    does not move when a RUN finishes. Attaching the state inside that read model would pin
    "running" for as long as nothing wrote to the queue — the card would then refuse to offer
    the apply the server had already started accepting, which is the same defect pointing the
    other way.
    """
    c, tmp = web
    mk_run(tmp / "routines" / "rev", "20260709-182000", "running")
    _queued(c.app.state.server, "rev", "20260709-182000", ["main.md — x"])
    assert "FINISHED run" in c.get("/api/pending-creations").json()[0]["revise_blocked"]
    mk_run(tmp / "routines" / "rev", "20260709-182000", "finished")   # the run ends; queue same
    [row] = c.get("/api/pending-creations").json()
    assert row["run_state"] == "finished" and row["revise_blocked"] == ""


def test_a_run_the_daemon_still_holds_active_is_a_refusal_the_card_reads(web):
    """F885 read the proposing run's state off its status.json, and the ACT needs the daemon's
    active map clear: the engine writes a terminal status BEFORE its process winds down, and
    `runner_reap.reap` pops the map only once that process exits. In that window the card was
    enabled, the route accepted — and `resume_terminal` failed with a sentence naming the very
    run as the one blocking it. The operator clicked `apply it` on folder-reorg at 18:23:43 and
    again at 18:24:26, and both toasts read "another run of folder-reorg is already active
    (folder-reorg:20261206-171019)".
    """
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
    """The route files the approval as LIVE freight before resuming. Left behind by a resume
    that did not happen, the reap's stranded-message sweep wakes the run as an ORDINARY leg
    carrying "your recipe is writable to you on THIS leg only" — with no unlock, because the
    route cleared the marker. folder-reorg's leg of 2026-12-06 18:25 was refused `edit_file`
    on its own recipe, spent its window asking the operator for `action:write_recipe`, and he
    had to answer and approve a third time. The marker and the arming are given back; so is
    the message.
    """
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
    """Only the recipe-revision card asks this question — a goal-reached or creation row must
    not grow fields its own card would have to ignore."""
    c, _tmp = web
    pending.queue(c.app.state.server, kind="goal-reached", routine="rev", run_id="rev:1",
                  fields={"outcomes": []}, summary="finish line reached")
    [row] = c.get("/api/pending-creations").json()
    assert "revise_blocked" not in row and "run_state" not in row
