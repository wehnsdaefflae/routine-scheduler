"""An approved recipe revision is spent only by a leg that wrote its own finish: a leg that dies
first leaves the operator's lines and the card standing, for a bounded number of attempts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from helpers import server_for
from rsched.core.paths import atomic_write_json, read_json
from rsched.endpoints.base import EndpointError
from rsched.engine.finish import recipeproposal, reviseleg
from rsched.engine.loop.runtime import run_routine
from rsched.messages import pending
from rsched.messages.inbox import file_message
from rsched.runs import revise
from rsched.runs.revise import MAX_ARMS, NARROW, REVISE_MARKER, write_revise_marker
from run_builders import mk_run
from scripted_endpoint import finish
from scripted_run import probe
from servers import authed_client, make_test_server

TS = "20261106-090000"
LINES = ["main.md — drop step 4"]


def _queued(server, slug: str) -> dict:
    """The card proposing `LINES` as a revision of the routine's own recipe."""
    run_id = f"{slug}:{TS}"
    return pending.queue(server, kind=recipeproposal.KIND, routine=slug, run_id=run_id,
                         fields={"lines": LINES, "run_id": run_id},
                         summary="proposes a revision to its own recipe")


# ---- the route: a durable record first, and arming does not consume the card -----------------

@pytest.fixture
def web(tmp_path, make_routine):
    """A finished run whose card waits, behind an app that resumes nothing:
    (client, routines home, run dir, card, what each resume answers)."""
    d = make_routine(slug="rev")
    resumed = SimpleNamespace(starts=True)

    async def resume(cfg, ts=None, *, reason=""):
        return f"{cfg.slug}:{ts}" if resumed.starts else None

    with authed_client(make_test_server(tmp_path)) as c:
        c.app.state.runner.resume_terminal = resume
        yield c, d.parent, mk_run(d, TS, "finished"), _queued(c.app.state.server, "rev"), resumed


def test_arming_records_the_approved_lines_and_leaves_the_card_standing(web):
    """The record is written before the resume and the card stays until the leg writes a finish:
    a leg that died on its first model call would otherwise destroy the approval."""
    c, home, run_dir, card, _ = web
    r = c.post(f"/api/pending-creations/{card['id']}/revise")
    assert r.status_code == 200, r.text
    assert r.json()["arms"] == 1
    assert revise.approved_lines(run_dir) == LINES
    assert revise.armed(run_dir)["proposal"] == card["id"]
    assert [row["id"] for row in pending.load_all(home)] == [card["id"]]


def test_a_refused_resume_gives_the_attempt_back(web):
    """No leg ran, so none was spent."""
    c, home, run_dir, card, resumed = web
    resumed.starts = False
    assert c.post(f"/api/pending-creations/{card['id']}/revise").status_code == 409
    assert revise.arms_spent(run_dir) == 0
    assert not (run_dir / REVISE_MARKER).exists()
    assert len(pending.load_all(home)) == 1


def test_a_card_at_the_cap_says_what_the_route_would_refuse_with(web):
    """The cap keeps a kept approval from becoming a loop, and no click is spent finding out."""
    c, _, run_dir, card, _ = web
    for _ in range(MAX_ARMS):
        assert c.post(f"/api/pending-creations/{card['id']}/revise").status_code == 200
    (row,) = c.get("/api/pending-creations").json()
    r = c.post(f"/api/pending-creations/{card['id']}/revise")
    assert r.status_code == 409
    assert row["revise_blocked"] == r.json()["detail"]
    assert str(MAX_ARMS) in row["revise_blocked"]
    assert revise.arms_spent(run_dir) == MAX_ARMS


def test_a_second_attempt_keeps_the_operators_own_wording(web):
    """The card's lines stay the run's. A plain second click would otherwise resume on the phrasing
    the operator replaced, and present it as theirs."""
    c, _, run_dir, card, _ = web
    url = f"/api/pending-creations/{card['id']}/revise"
    edited = ["main.md — delete step 2 entirely"]
    assert c.post(url, json={"lines": edited}).json()["edited"] is True
    again = c.post(url)
    assert again.status_code == 200, again.text
    assert again.json()["lines"] == edited and again.json()["edited"] is True
    instruction = read_json(run_dir / REVISE_MARKER)["instruction"]
    assert edited[0] in instruction and LINES[0] not in instruction
    assert "THE LINES BELOW ARE HIS" in instruction


# ---- the leg's ending: only a finish the model wrote consumes the approval -------------------

DEAD_CHAIN = EndpointError("502 Bad Gateway; chain exhausted")
READS = {"say": "Reading it first.", "kind": "read_file", "path": "main.md"}


@pytest.fixture
def approved(make_routine, scripted):
    """A finished run whose card is approved; `leg(*replies)` arms one leg and runs it to its end,
    and `result()` is what that leg left for the operator to read."""
    d = make_routine(slug="rev")
    server = server_for(d)
    scripted([probe(), finish(summary="task done")])
    _, run_dir = run_routine(d, server, run_ts=TS)
    card = _queued(server, "rev")

    def leg(*replies) -> None:
        text = "The operator approved: " + "; ".join(LINES)
        revise.arm(run_dir, proposal=card["id"], lines=LINES)
        write_revise_marker(run_dir, text, leg=NARROW)
        file_message(d, text, via="web-converse")
        scripted(list(replies))
        run_routine(d, server, run_ts=TS, resume_from=TS)

    return SimpleNamespace(
        run_dir=run_dir, card=card["id"], leg=leg,
        cards=lambda: [row["id"] for row in pending.load_all(server.routines_home)],
        result=lambda: (run_dir / "result.md").read_text(encoding="utf-8"))


def test_a_written_finish_consumes_the_approval(approved):
    """The leg read the lines and said what it did with them, which is all that was approved."""
    approved.leg({"say": "Making the approved edit.", "kind": "edit_file", "path": "main.md",
                  "anchor": "as few actions as possible", "replacement": "as few as needed"},
                 finish(summary="main.md: step 1 reworded"))
    assert approved.cards() == []
    assert not revise.arm_record_path(approved.run_dir).exists()
    assert "was NOT applied" not in approved.result()


def test_a_leg_no_model_answered_keeps_the_approval_and_costs_no_attempt(approved):
    """The cap counts legs that died AT THE WORK: one provider outage would otherwise spend every
    attempt in seconds. The record survives at zero, because an edited wording is held nowhere
    else once the leg is gone."""
    approved.leg(DEAD_CHAIN)
    assert approved.cards() == [approved.card]
    assert revise.approved_lines(approved.run_dir) == LINES
    assert revise.arms_spent(approved.run_dir) == 0
    assert "was NOT applied" in approved.result() and approved.card in approved.result()
    assert f"{MAX_ARMS} of {MAX_ARMS} attempts left" in approved.result()


def test_a_leg_that_spends_its_window_keeps_the_approval_too(approved):
    """The engine ended it, so it wrote no finish either."""
    approved.leg(*({**READS, "start_line": n + 1} for n in range(reviseleg.LEG_TURNS + 4)))
    assert approved.cards() == [approved.card]
    assert "was NOT applied" in approved.result()


def test_legs_that_die_at_the_work_are_counted_until_the_card_is_retired(approved):
    """These legs read the recipe and left the edit unmade. The transcript confirms each charge,
    so the check made at the cap lowers nothing."""
    for spent in range(1, MAX_ARMS + 1):
        assert revise.arm_blocker(approved.run_dir) == ""
        approved.leg(READS, DEAD_CHAIN)
        assert revise.arms_spent(approved.run_dir) == spent
        if spent < MAX_ARMS:
            assert f"{MAX_ARMS - spent} of {MAX_ARMS} attempts left" in approved.result()
    assert approved.cards() == [approved.card]
    assert revise.legs_that_reached_the_work(approved.run_dir) == MAX_ARMS
    assert str(MAX_ARMS) in revise.arm_blocker(approved.run_dir)
    assert revise.arms_spent(approved.run_dir) == MAX_ARMS


# ---- at the cap the count is checked against the transcript ----------------------------------

def _charge(run_dir, arms: int) -> None:
    """An approval on record as having spent `arms` attempts, whoever spent them."""
    revise.arm(run_dir, proposal="pc-x", lines=LINES)
    atomic_write_json(revise.arm_record_path(run_dir), {**revise.armed(run_dir), "arms": arms})


def test_a_charge_the_transcript_does_not_support_is_given_back_at_the_cap(approved):
    """A leg killed before its own ending is never refunded there, and three of them would retire
    an approval nobody worked on. The correction is WRITTEN, so the record agrees with the
    transcript, and the lines survive it."""
    approved.leg(DEAD_CHAIN)
    _charge(approved.run_dir, MAX_ARMS)
    assert revise.legs_that_reached_the_work(approved.run_dir) == 0
    assert revise.arm_blocker(approved.run_dir) == ""
    assert read_json(revise.arm_record_path(approved.run_dir))["arms"] == 0
    assert revise.approved_lines(approved.run_dir) == LINES


def test_with_no_transcript_the_cap_keeps_refusing(tmp_path):
    """The cap is a safety rail, and no evidence is not evidence that nothing was tried."""
    _charge(tmp_path, MAX_ARMS)
    assert revise.legs_that_reached_the_work(tmp_path) is None
    assert str(MAX_ARMS) in revise.arm_blocker(tmp_path)
    assert revise.arms_spent(tmp_path) == MAX_ARMS


@pytest.mark.parametrize("arms", range(1, MAX_ARMS))
def test_below_the_cap_the_transcript_is_never_read(tmp_path, monkeypatch, arms):
    """The Decisions page asks this for every card on every render, and streaming a transcript for
    what the count already answers is too dear. This transcript exists and supports no charge, so
    a read would show."""
    _charge(tmp_path, arms)
    (tmp_path / "transcript.jsonl").write_text(
        '{"type": "finish", "payload": {"revise_leg": {"status": "ok"}}}\n', encoding="utf-8")
    read = []
    monkeypatch.setattr(revise, "stream_events", lambda path: read.append(path) or [])
    assert revise.arm_blocker(tmp_path) == ""
    assert read == [] and revise.arms_spent(tmp_path) == arms
