"""A one-shot on the hook stream: its arming is a `schedule` hook, each ending a later row about the
same id, and the stream alone answers what fires next. The spool stays the source: a row that cannot
be written stops nothing.
"""

import json
from datetime import UTC, datetime, timedelta

from helpers import tmp_server
from rsched.hooks import store as hookstore
from rsched.hooks.model import TRIGGERS, split_addressee
from rsched.scheduling import schedule_once, scheduleproj


def _record(fire_at=None, **over):
    """One armed-request record; `fire_at` is a datetime or an already formatted stamp."""
    if fire_at is None:
        fire_at = datetime.now(UTC) + timedelta(hours=3)
    rec = {"id": "so-abc12345",
           "fire_at": fire_at if isinstance(fire_at, str) else fire_at.isoformat(),
           "reason": "re-check the funder page", "requested_by": "freelance-radar:20260714",
           "created": "2026-07-14T07:00:00+02:00"}
    rec.update(over)
    return rec


def test_an_armed_one_shot_is_a_schedule_hook():
    assert "schedule" in TRIGGERS
    rec = _record()

    hook = scheduleproj.hook_of_request(rec, "freelance-radar")

    assert hook.trigger["kind"] == "schedule"
    assert hook.trigger["at"] == rec["fire_at"]
    assert hook.source == "schedule_once"
    assert hook.delivery == "fire"


def test_the_addressee_is_the_routine_that_will_run_not_the_one_that_armed_it():
    """One routine may arm another; read the other way it looks like a message back to the armer."""
    hook = scheduleproj.hook_of_request(
        _record(requested_by="scheduler-builder:20261109"), "tax-return")

    assert hook.addressee == "routine:tax-return"
    assert hook.payload["requested_by"] == "scheduler-builder:20261109"
    assert hook.origin["routine"] == "scheduler-builder:20261109"


def _request_of_hook(hook) -> tuple[str, dict]:
    """The inverse of `hook_of_request`: the slug it fires and the request record as the spool
    stores it. It lives here because inverting a hook is something only this proof wants —
    production reads the spool itself, which is the source, and never reconstructs a request
    from the stream row.
    """
    _kind, slug = split_addressee(hook.addressee)
    payload = hook.payload or {}
    return slug, {"id": hook.id,
                  "fire_at": str((hook.trigger or {}).get("at") or ""),
                  "reason": str(payload.get("reason") or ""),
                  "requested_by": str(payload.get("requested_by") or ""),
                  "created": hook.ts}


def test_a_request_the_spool_actually_wrote_round_trips(tmp_path):
    """Against the record the spool really writes, with every key it stores: a row that cannot be
    inverted has lost something."""
    server = tmp_server(tmp_path)
    fire_at = datetime.now(UTC) + timedelta(days=2)
    rec = schedule_once.arm(server.routines_home, "uir", fire_at=fire_at,
                            reason="check the mirror", requested_by="ui")

    slug, back = _request_of_hook(scheduleproj.hook_of_request(rec, "uir"))

    assert slug == "uir"
    assert back == rec


def test_arming_puts_the_row_on_the_stream(tmp_path):
    server = tmp_server(tmp_path)
    rec = _record()

    hook_id = scheduleproj.record_armed(server.routines_home, rec, "uir")

    assert hook_id
    hooks = [h for h in hookstore.read_hooks(server.routines_home)
             if h.source == "schedule_once"]
    assert len(hooks) == 1
    assert hooks[0].trigger == {"kind": "schedule", "at": rec["fire_at"]}
    assert hooks[0].disposition == "open"


def test_each_ending_is_one_later_row_about_the_same_id(tmp_path):
    """The arming row is never edited, so a reader folds the stream before it orders what is left."""
    server = tmp_server(tmp_path)
    scheduleproj.record_armed(server.routines_home, _record(), "uir")

    scheduleproj.record_event(server.routines_home, hook_id="so-abc12345", event="fired",
                              detail="fired uir as uir:20260714-100000")

    rows = [h for h in hookstore.read_hooks(server.routines_home)
            if h.source == "schedule_once"]
    assert [r.id for r in rows] == ["so-abc12345", "so-abc12345"]
    assert rows[1].trigger["event"] == "fired"
    assert rows[1].disposition == "settled"
    assert scheduleproj.TERMINAL_EVENTS == ("fired", "cancelled", "skipped")


def test_an_event_outside_the_vocabulary_is_refused_not_written(tmp_path):
    server = tmp_server(tmp_path)

    assert scheduleproj.record_event(server.routines_home, hook_id="so-1", event="exploded") == ""
    assert [h for h in hookstore.read_hooks(server.routines_home)
            if h.source == "schedule_once"] == []


def test_a_stream_that_cannot_be_written_never_stops_a_one_shot_being_armed(tmp_path,
                                                                            monkeypatch):
    """The spool is the source and this row a diagnostic."""
    server = tmp_server(tmp_path)
    monkeypatch.setattr(hookstore, "append",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("read-only fs")))

    assert scheduleproj.record_armed(server.routines_home, _record(), "uir") == ""


def test_what_is_about_to_fire_is_answerable_from_the_stream_alone(tmp_path):
    server = tmp_server(tmp_path)
    now = datetime.now(UTC)
    for i, (slug, hours) in enumerate([("uir", 1), ("tax-return", 30), ("digest", 5)]):
        scheduleproj.record_armed(
            server.routines_home,
            _record(fire_at=now + timedelta(hours=hours), id=f"so-{i}"), slug)

    armed = [h for h in hookstore.read_hooks(server.routines_home)
             if h.source == "schedule_once" and h.disposition == "open"]
    soon = scheduleproj.due_before(armed, now + timedelta(hours=24))

    assert [h.addressee for h in soon] == ["routine:uir", "routine:digest"], \
        "soonest first; the 30h one is outside the window"


def test_a_row_with_no_readable_instant_is_left_out_rather_than_read_as_due(tmp_path):
    """An unreadable instant must never sort as imminent."""
    server = tmp_server(tmp_path)
    scheduleproj.record_armed(server.routines_home, _record(id="so-ok"), "uir")
    scheduleproj.record_armed(server.routines_home,
                              {**_record(id="so-bad"), "fire_at": "whenever"}, "uir")

    armed = [h for h in hookstore.read_hooks(server.routines_home) if h.disposition == "open"]

    assert scheduleproj.fires_at(
        next(h for h in armed if h.id == "so-bad")) is None
    assert [h.id for h in scheduleproj.due_before(
        armed, datetime.now(UTC) + timedelta(days=400))] == ["so-ok"]


def test_the_instant_is_compared_as_an_instant_whatever_offset_wrote_it(tmp_path):
    """Stamps carry the host's offset, so a comparison of strings moves the window's edge by it."""
    server = tmp_server(tmp_path)
    base = datetime.now(UTC) + timedelta(hours=2)
    scheduleproj.record_armed(
        server.routines_home,
        _record(id="so-tz", fire_at=base.astimezone(
            datetime.now().astimezone().tzinfo).isoformat()), "uir")

    armed = [h for h in hookstore.read_hooks(server.routines_home) if h.disposition == "open"]
    when = scheduleproj.fires_at(armed[0])

    assert when is not None
    assert abs((when - base).total_seconds()) < 1


def test_the_spool_file_is_untouched_by_the_projection(tmp_path):
    """The daemon fires from the spool alone, so its record holds exactly what it reads."""
    server = tmp_server(tmp_path)
    fire_at = datetime.now(UTC) + timedelta(hours=6)

    rec = schedule_once.arm(server.routines_home, "uir", fire_at=fire_at, reason="r",
                            requested_by="ui")
    path = schedule_once.request_path(server.routines_home, "uir", rec["id"])
    on_disk = json.loads(path.read_text(encoding="utf-8"))

    assert on_disk == rec
    assert set(on_disk) == {"id", "fire_at", "reason", "requested_by", "created"}
