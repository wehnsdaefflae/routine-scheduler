"""Writing the library's reminders from a run: the `reminders: global` dial and the approval decide
who may, a row's reach decides only where it fires, and what did not happen is said so."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from helpers import prompt_text, reminder, server_for, set_capabilities
from reminder_builders import finish_run, run_with_reminders, stream_rows
from rsched.engine.asks.protocol import _free_qid
from rsched.engine.reminders import write
from rsched.engine.reminders.layer import ReminderState
from rsched.messages.questions import file_question, resolve_question
from rsched.reminders import curated, store
from scripted_endpoint import finish, write_file
from scripted_run import TS

#: A curated row the routine under test does not list, so it is never in that run's live set.
UNLISTED = "rem-20261002-013125-2"


def _curated(d, *, rid=UNLISTED, reach="listed", regex="^util:web-request .*--out ",
             desc="it overwrites the destination without asking"):
    home = server_for(d).reminders_home
    curated.write_global(home, reminder(rid, regex, desc, scope="global", reach=reach))
    return home


def test_a_global_write_lands_in_the_library_when_the_dial_is_autonomous(
        make_routine, scripted):
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "add", "scope": "global", "regex": "^util:fs-ops mv ",
                           "reach": "universal",
                           "description": "mv over an existing destination overwrites it silently"}},
               finish()]
    d, _ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        dial="global", remind_confirm="never")
    home = server_for(d).reminders_home
    written = sorted(home.glob("*.json"))
    assert len(written) == 1
    rec = json.loads(written[0].read_text(encoding="utf-8"))
    assert rec["regex"] == "^util:fs-ops mv " and rec["id"].startswith("rem-")
    assert rec["reach"] == "universal"
    assert store.load_local(d)[0] == []            # a global reminder is NOT in the local store


def test_a_local_reminder_may_be_promoted_to_the_shared_store(make_routine, scripted):
    """Promotion is an add at global scope and then a delete of the local one, so the
    duplicate check is per store: a local reminder shadowing a curated one is the union's
    designed precedence."""
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "add", "scope": "global", "regex": "^util:fs-ops mv ",
                           "reach": "universal",
                           "description": "mv over an existing destination overwrites it silently"}},
               {**write_file("state/b.txt"), "remind": {"op": "delete", "id": "rem-p"}},
               finish()]
    d, ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        dial="global", remind_confirm="never",
        local=[reminder(rid="rem-p", regex="^util:fs-ops mv ", desc="proven locally")])
    written = sorted(server_for(d).reminders_home.glob("*.json"))
    assert len(written) == 1                       # the promotion landed
    assert store.load_local(d)[0] == []            # …and the local copy is gone
    assert "already live" not in prompt_text(ep)


@pytest.mark.parametrize("op", [
    {"op": "delete", "id": "rem-cur"},
    {"op": "revise", "id": "rem-cur", "description": "rewritten by a routine at local"},
])
def test_a_routine_at_local_cannot_write_a_curated_reminder_by_its_id(make_routine, scripted,
                                                                      op):
    """A revise or delete need not name a scope, so the dial is asked about the reminder the
    id resolves to; the refusal names the way out."""
    d = make_routine(slug="remr")
    home = server_for(d).reminders_home
    curated.write_global(home, reminder(rid="rem-cur", regex="^util:danger", desc="curated caution",
                                        scope="global"))
    set_capabilities(d, reminders="local", remind_confirm="creations")
    replies = [{**write_file("state/a.txt"), "remind": op}, finish()]
    ep, _events = finish_run(d, scripted, replies)
    rec = json.loads(curated.global_path(home, "rem-cur").read_text(encoding="utf-8"))
    assert rec["description"] == "curated caution"            # the library copy is untouched
    shown = prompt_text(ep)
    assert "rem-cur is a global reminder, so nothing was" in shown
    assert "reminders:global" in shown                        # …and the way out is named


def test_a_curated_add_never_takes_the_id_of_a_reminder_that_does_not_reach_it(
        make_routine, scripted):
    """The live set holds only what reaches this routine, so an id is picked against the
    whole store: otherwise the write overwrites another kind of work's caution."""
    d = make_routine(slug="remr")
    home = server_for(d).reminders_home
    curated.write_global(home, reminder(rid=f"rem-{TS}-1", regex="^util:gpu-submit",
                                        desc="the shared GPU's caution", scope="global",
                                        reach="listed"))
    set_capabilities(d, reminders="global", remind_confirm="never")
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "add", "scope": "global", "regex": "^util:fs-ops mv ",
                           "reach": "universal", "description": "mv overwrites silently"}},
               finish()]
    finish_run(d, scripted, replies)
    kept = json.loads(curated.global_path(home, f"rem-{TS}-1").read_text(encoding="utf-8"))
    assert kept["regex"] == "^util:gpu-submit"                 # untouched
    assert {r["regex"] for r in curated.records(home)} == {"^util:gpu-submit",
                                                            "^util:fs-ops mv "}


def test_a_curator_deletes_a_listed_row_it_does_not_itself_hold(make_routine, scripted):
    """Reach decides when a row fires, not who may curate it."""
    d = make_routine(slug="remcur")
    home = _curated(d)
    set_capabilities(d, reminders="global", remind_confirm="never")
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "delete", "scope": "global", "id": UNLISTED}},
               finish()]
    ep, _events = finish_run(d, scripted, replies)
    assert curated.records(home) == []                       # the row is GONE from the library
    assert not curated.global_path(home, UNLISTED).exists()
    shown = prompt_text(ep)
    assert f"{UNLISTED} deleted (global)" in shown


def test_a_curator_revises_a_listed_row_it_does_not_itself_hold(make_routine, scripted):
    """A field the op does not name keeps its value."""
    d = make_routine(slug="remcur")
    home = _curated(d)
    set_capabilities(d, reminders="global", remind_confirm="never")
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "revise", "scope": "global", "id": UNLISTED,
                           "description": "the util refuses this now"}},
               finish()]
    finish_run(d, scripted, replies)
    rec = json.loads(curated.global_path(home, UNLISTED).read_text(encoding="utf-8"))
    assert rec["description"] == "the util refuses this now"
    assert rec["regex"] == "^util:web-request .*--out "     # unnamed fields keep their value
    assert rec["reach"] == "listed"


def test_a_typo_and_a_row_out_of_reach_are_told_apart(make_routine, scripted):
    """With `scope: global` the miss is about the library; without it, about this run's live
    set, naming the way out."""
    d = make_routine(slug="remcur")
    _curated(d)
    set_capabilities(d, reminders="global", remind_confirm="never")
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "delete", "scope": "global", "id": "rem-20200101-000000-9"}},
               {**write_file("state/b.txt"),
                "remind": {"op": "delete", "id": UNLISTED}},
               finish()]
    ep, _events = finish_run(d, scripted, replies)
    shown = prompt_text(ep)
    assert "is in the shared store" in shown                # the library was consulted
    assert "is live for this run" in shown                  # the other miss, named differently
    assert "name `scope: global`" in shown                  # …with the way out


@pytest.mark.parametrize("reach", ["listed", "universal"])
def test_a_curated_delete_waits_for_approval_whatever_its_reach(make_routine, scripted, reach):
    """An approval nobody answers leaves the store unchanged and says so. The zero timeout
    takes that path without waiting."""
    d = make_routine(slug="remcur", budgets={"ask_timeout_min": 0})
    home = _curated(d, reach=reach)
    set_capabilities(d, reminders="global", remind_confirm="always")
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "delete", "scope": "global", "id": UNLISTED}},
               finish()]
    ep, _events = finish_run(d, scripted, replies)
    assert [r["id"] for r in curated.records(home)] == [UNLISTED]      # nothing applied
    shown = prompt_text(ep)
    assert f"the approval for delete of global reminder {UNLISTED} is still open" in shown
    assert "the store is unchanged" in shown


def test_a_curated_row_that_would_not_go_is_not_reported_deleted(make_routine, scripted,
                                                                 monkeypatch):
    d = make_routine(slug="remcur")
    home = _curated(d)
    set_capabilities(d, reminders="global", remind_confirm="never")
    monkeypatch.setattr(curated, "delete_global", lambda _home, _rid: False)
    replies = [{**write_file("state/a.txt"),
                "remind": {"op": "delete", "scope": "global", "id": UNLISTED}},
               finish()]
    ep, _events = finish_run(d, scripted, replies)
    assert [r["id"] for r in curated.records(home)] == [UNLISTED]
    shown = prompt_text(ep)
    assert f"{UNLISTED} was NOT deleted" in shown and f"{UNLISTED} deleted" not in shown


def test_a_curated_deletion_is_not_recorded_as_the_routines_own(make_routine):
    """Its history is the library's git log; a hook row addressed to `self` would make one
    routine's view of a shared store read as that routine's own fact."""
    d = make_routine(slug="curator")
    server = server_for(d)
    row = reminder("rem-9", "^shell: curl", scope="global")
    curated.write_global(server.reminders_home, row)
    loop = SimpleNamespace(
        reminders=ReminderState(live=[row]),
        ctx=SimpleNamespace(routine=SimpleNamespace(slug="curator", dir=d), server=server,
                            run_id="curator:1"))
    write.remove(loop, row)
    assert loop.reminders.live == [] and curated.records(server.reminders_home) == []
    assert stream_rows(d.parent, "rem-9") == []


def test_the_denied_scope_routes_to_an_answerable_access_request(make_routine, scripted):
    """A denial sends the run to `ask_user` with a `reminders:` request, so the request
    validator has to accept one."""
    replies = [{"say": "The shared store would carry this.", "kind": "ask_user", "mode": "deferred",
                "question": "May I keep this caution in the shared library store?",
                "request": "reminders:global"},
               finish()]
    _d, _ep, events = run_with_reminders(make_routine, scripted, replies)
    asked = [e for e in events if e["type"] == "question"]
    assert asked, "the request was refused instead of reaching the user"
    assert asked[0]["payload"]["request"] == ["reminders:global"]


def test_two_asks_in_one_turn_get_two_decision_records(tmp_path):
    """A curated op riding an `ask_user` files a second question on the same turn, so ids
    are taken against what is still open: a shared id would let the answer settle the wrong
    question."""
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=tmp_path), run_ts=TS, turn=5,
                          root_routine_dir=tmp_path)
    first = _free_qid(ctx)
    assert first == f"q-{TS}-5"
    file_question(tmp_path, first, "Which venue?", [], TS)
    second = _free_qid(ctx)
    assert second == f"q-{TS}-5-2" and second != first
    file_question(tmp_path, second, "Approve the global reminder?", [], TS)
    assert _free_qid(ctx) == f"q-{TS}-5-3"
    # both records survive, so the user answers the question they were actually asked
    assert sorted(p.name for p in (tmp_path / "questions" / "pending").glob("*.json")) == [
        f"q-{TS}-5-2.json", f"q-{TS}-5.json"]
    # a SETTLED record frees its id again — the check is against what is still open
    resolve_question(tmp_path, first)
    assert _free_qid(ctx) == first
