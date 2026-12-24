"""`GET /api/questions` is BOUNDED (F810, `readmodels/decisions/decisions_window.py`)."""

import pytest

from rsched.core.paths import atomic_write_json
from rsched.messages import answerfile, patchreceipt
from rsched.readmodels.decisions import decisions_window
from servers import authed_client, make_test_server


@pytest.fixture
def client(tmp_path, make_routine):
    make_routine(slug="alpha")
    make_routine(slug="beta")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


def _pending(tmp, slug, qid, **extra):
    atomic_write_json(tmp / "routines" / slug / "questions" / "pending" / f"{qid}.json",
                      {"qid": qid, "question": f"Open {qid}?", "options": ["yes", "no"],
                       "asked": "20261101", "mode": "deferred", **extra})


def _archived(tmp, slug, qid, consumed):
    """A settled record exactly as `_archive_answer` leaves it: the ask's machinery included."""
    atomic_write_json(tmp / "routines" / slug / "questions" / "answered" / f"{qid}.json",
                      {"qid": qid, "question": f"Settled {qid}?", "options": ["a", "b"],
                       "default": "a", "batch": "b-1", "class": "closing",
                       "request": ["util:x"], "asked": "20261001", "mode": "deferred",
                       "answered": True, "answer": "a", "answer_source": "web",
                       "answered_ts": consumed, "consumed": consumed,
                       "decision": "declined", "reason": "not now"})


def _get(c, **params):
    r = c.get("/api/questions", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_default_read_carries_every_open_decision_and_no_history(client):
    """The badge's 30 s read: what waits, whole — and none of the archive."""
    c, tmp = client
    _pending(tmp, "alpha", "q-open")
    _archived(tmp, "alpha", "q-old", "2026-10-01T08:00:00+02:00")
    page = _get(c)
    assert [q["qid"] for q in page["items"]] == ["q-open"]
    assert page["items"][0]["options"] == ["yes", "no"], "an OPEN ask is never projected"
    assert page["settled_total"] == 1, "the archive is counted even when none of it is sent"
    assert "?settled=" in page["settled_note"], "a routine reading the API is told of the cut"
    assert "settled_note" not in _get(c, settled=1), "nothing left out, nothing to say"


def test_an_answer_still_in_flight_is_always_sent(client):
    """Answered but not yet taken by a run: it is not history, so no window cuts it."""
    c, tmp = client
    _pending(tmp, "alpha", "q-flight")
    answerfile.write(tmp / "routines" / "alpha", "q-flight", {"qid": "q-flight", "text": "yes"})
    row = next(q for q in _get(c)["items"] if q["qid"] == "q-flight")
    assert row["answered"] is True and row["answer"] == "yes"


def test_the_window_is_the_newest_across_the_instance_as_instants(client):
    """Newest first by when a run took the answer, across routines — compared as INSTANTS:
    the second stamp is the later moment although it sorts lower as text (F771's DST trap)."""
    c, tmp = client
    _archived(tmp, "alpha", "q-1", "2026-10-25T02:40:00+02:00")
    _archived(tmp, "beta", "q-2", "2026-10-25T02:07:00+01:00")   # 27 min LATER
    _archived(tmp, "alpha", "q-3", "2026-09-01T08:00:00+02:00")
    page = _get(c, settled=2)
    assert [q["qid"] for q in page["items"]] == ["q-2", "q-1"]
    assert page["settled_total"] == 3


def test_a_settled_row_carries_only_what_its_receipt_reads(client):
    c, tmp = client
    _archived(tmp, "alpha", "q-s", "2026-10-01T08:00:00+02:00")
    row = _get(c, settled=5)["items"][0]
    assert set(row) <= decisions_window.SETTLED_FIELDS
    for gone in ("options", "default", "batch", "class", "request", "answered_ts"):
        assert gone not in row, gone
    assert row["question"] == "Settled q-s?" and row["answer"] == "a"
    assert row["decision"] == "declined" and row["reason"] == "not now"
    assert row["settled"] is True and row["answered"] is True


def test_a_settled_row_keeps_what_became_of_its_config_patch(client):
    """R3862. The Decisions page's Unapplied band holds answered rows whose patch nobody has
    ruled on, and a DISMISSAL is what takes a row out of it. Projected away here, a settled
    dismissed row would come back over the wire looking unruled — so the band the operator had
    just cleared would reappear on the next read, which reads as "didn't work"."""
    c, tmp = client
    atomic_write_json(tmp / "routines" / "alpha" / "questions" / "answered" / "q-d.json",
                      {"qid": "q-d", "question": "Raise it?", "options": ["a", "b"],
                       "asked": "20261001", "mode": "deferred", "answered": True,
                       "answer": "leave it", "consumed": "2026-10-01T08:00:00+02:00",
                       "config_patch": {"budgets": {"max_turns": 600}},
                       "config_patch_applied": False, "config_patch_dismissed": True})
    row = next(q for q in _get(c, settled=5)["items"] if q["qid"] == "q-d")
    assert row["config_patch_dismissed"] is True, (
        f"the patch's verdict is part of a settled receipt: {row}")
    assert row["config_patch_applied"] is False and row["config_patch"], row


def test_routine_narrows_every_row_to_its_own(client):
    """An API caller reading its OWN history (self-audit at orient) gets it whole, not the
    fleet's newest few."""
    c, tmp = client
    _pending(tmp, "alpha", "q-a")
    _pending(tmp, "beta", "q-b")
    _archived(tmp, "beta", "q-bs", "2026-10-01T08:00:00+02:00")
    _archived(tmp, "alpha", "q-as", "2026-10-02T08:00:00+02:00")
    page = _get(c, routine="beta", settled=25)
    assert [q["qid"] for q in page["items"]] == ["q-b", "q-bs"]
    assert page["settled_total"] == 1


def test_the_window_is_bounded(client):
    c, _tmp = client
    over = decisions_window.SETTLED_MAX + 1
    assert c.get("/api/questions", params={"settled": over}).status_code == 422
    assert c.get("/api/questions", params={"settled": -1}).status_code == 422


def test_a_proposal_for_a_deleted_routine_says_its_target_is_gone(client):
    """A `config_target` is resolved when the question is ASKED, and a DELETION since leaves
    the card offering `approve & apply` over a PATCH that can only 404 — one such card was
    clicked 17 times in ten hours. The row now carries the fact, so the band renders read-only
    instead of a control that cannot work (`web/decision_pickup.TARGET_GONE`).
    """
    c, tmp = client
    _pending(tmp, "alpha", "q-live", config_patch={"budgets": {"max_turns": 90}},
             config_target="beta")
    _pending(tmp, "alpha", "q-dead", config_patch={"budgets": {"max_turns": 90}},
             config_target="deleted-routine")
    rows = {q["qid"]: q for q in _get(c)["items"]}
    assert rows["q-dead"]["config_target_gone"] is True
    assert "config_target_gone" not in rows["q-live"], "a live target must not be flagged"


def test_a_proposal_for_the_asker_itself_is_never_flagged(client):
    """A record with no `config_target` patches the asker's own surface, so there is no target
    to have gone — and a row stamped by accident would hide a working button."""
    c, tmp = client
    _pending(tmp, "alpha", "q-own", config_patch={"budgets": {"max_turns": 90}})
    row, = [q for q in _get(c)["items"] if q["qid"] == "q-own"]
    assert "config_target_gone" not in row


def _patched(tmp, slug, qid, consumed, **verdict):
    """A settled answer whose question carried a `config_patch`, with its patch `verdict`."""
    atomic_write_json(tmp / "routines" / slug / "questions" / "answered" / f"{qid}.json",
                      {"qid": qid, "question": f"Patch {qid}?", "asked": "20261001",
                       "mode": "deferred", "answered": True, "answer": "yes",
                       "consumed": consumed, "config_patch": {"budgets": {"max_turns": 90}},
                       **verdict})


def test_an_unruled_patch_is_sent_at_any_age(client):
    """The Unapplied band and the badge read only what the window sends, so an answered patch
    nobody applied or dismissed that fell past the newest `settled` left both with nothing
    ruled on it. Such a row is sent whatever its age; a ruled-on one stays history."""
    c, tmp = client
    _archived(tmp, "alpha", "q-new", "2026-12-01T08:00:00+01:00")
    _patched(tmp, "alpha", "q-unruled", "2026-09-01T08:00:00+02:00",
             config_patch_applied=False)
    _patched(tmp, "beta", "q-dismissed", "2026-09-02T08:00:00+02:00",
             config_patch_applied=False, config_patch_dismissed=True)
    _patched(tmp, "beta", "q-applied", "2026-09-03T08:00:00+02:00", config_patch_applied=True)
    _patched(tmp, "beta", "q-unrecorded", "2026-09-04T08:00:00+02:00")
    assert [q["qid"] for q in _get(c)["items"]] == ["q-unruled"]
    page = _get(c, settled=1)
    assert [q["qid"] for q in page["items"]] == ["q-new", "q-unruled"]
    assert page["settled_total"] == 5
    assert page["settled_note"].startswith("3 of 5 "), page["settled_note"]
    assert [q["qid"] for q in _get(c, settled=5)["items"]].count("q-unruled") == 1, (
        "a row inside the window is not sent twice")


def test_unruled_is_the_pages_unapplied_predicate():
    """`unruled` is the server's copy of `questions-taxonomy.js` `unapplied`: withdrawn and
    audit rows are out, and only an explicit False counts as unapplied."""
    row = {"answered": True, "config_patch": {"x": 1}, "config_patch_applied": False}
    assert patchreceipt.unruled(row)
    for spoiled in ({"withdrawn": True}, {"meta": True}, {"answered": False},
                    {"config_patch": {}}, {"config_patch_dismissed": True},
                    {"config_patch_applied": True}):
        assert not patchreceipt.unruled({**row, **spoiled}), spoiled
    assert not patchreceipt.unruled({k: v for k, v in row.items()
                                     if k != "config_patch_applied"})
