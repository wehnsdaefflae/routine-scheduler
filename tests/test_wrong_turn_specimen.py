"""The `wrong_turn_detected` row carries its own SPECIMEN, bounded: a health row is durable and the action it describes is not — the rejected action lives only on the run's transcript, which retention deletes with the run directory, so a study of this corpus counted nineteen rows of one reason and could recover five of the actions. The row therefore keeps `action_line`, the rejected action's canonical one-line rendering (`engine/actionschema.canon`, the engine's only renderer, screened and capped by `engine/commandscreen.screened_canon`), and a reply that was not an action object at all carries no such field rather than a null every reader must handle.
"""

from __future__ import annotations

from pathlib import Path

from helpers import health_events, server_for
from rsched.engine.actions.actionschema import canon
from rsched.engine.loop import wrongturn
from rsched.engine.loop.runtime import run_routine
from rsched.health import health_events as health_events_module
from rsched.redaction import commandscreen
from rsched.redaction.captured_output import redaction
from rsched.secrets import secrets
from scripted_endpoint import finish

TS = "20261205-120000"

#: A valid, side-effect-free action — the turn that lands after the rejection.
READ = {"say": "Reading the recipe.", "kind": "read_file", "path": "main.md"}
#: An action that PARSES as an object and fails validation: `edit_file` requires `anchor`
#: (`engine/actions.KIND_FIELDS`). Its canonical rendering is what the row must carry.
HALF_EDIT = {"say": "Fixing the typo.", "kind": "edit_file", "path": "src/auth.py"}
#: The rendering `actionschema.canon` gives it — written out so the test pins the STRING a
#: later reader greps for, not merely agreement with whatever the renderer does today.
HALF_EDIT_LINE = "edit_file path=src/auth.py"

#: The five keys every health row carries; everything else on a row is event-specific and must
#: be documented where the vocabulary documents structured keys.
COMMON_KEYS = frozenset({"ts", "event", "routine", "run_id", "detail"})


def _rows(home: Path) -> list[dict]:
    return health_events(home, event=wrongturn.EVENT)


def _run(make_routine, scripted, replies, *, slug="specimenr"):
    """One scripted run, returning its routines_home."""
    d = make_routine(slug=slug)
    scripted(replies)
    status, _run_dir = run_routine(d, server_for(d), run_ts=TS)
    return d.parent, status


# --- the row carries the rejected action ------------------------------------------------


def test_a_rejected_action_is_filed_with_its_canonical_rendering(make_routine, scripted):
    """The whole point: the row identifies WHAT was rejected, not only what the validator
    said about it. `detail` was `str(exc)[:200]` and nothing else, so recovering the action
    meant finding the run directory."""
    home, status = _run(make_routine, scripted,
                        [HALF_EDIT, READ, finish(summary="done after one rejection")])
    assert status == "ok"
    rows = _rows(home)
    assert len(rows) == 1, rows
    assert rows[0]["reason"] == "schema_rejected"
    assert rows[0]["action_line"] == HALF_EDIT_LINE, rows[0]
    assert rows[0]["detail"], "the validator's message is still recorded beside the specimen"


def test_a_reply_that_is_no_action_at_all_carries_no_specimen(make_routine, scripted):
    """Prose instead of JSON parses to no object, so there is nothing to render. The field is
    ABSENT — `log_health_event` drops a None by design — rather than a null every reader of
    the corpus has to special-case."""
    home, status = _run(make_routine, scripted,
                        ["utter prose, no JSON at all", READ, finish(summary="done")])
    assert status == "ok"
    rows = _rows(home)
    assert len(rows) == 1, rows
    assert "action_line" not in rows[0], rows[0]


def test_every_structured_key_the_row_carries_is_documented(make_routine, scripted):
    """A reader keyed on the documented list sees nothing of an undocumented key — the
    `prompt_oversize_shrunk` failure, one layer down. So every event-specific key a real row
    carries must be named where `health_events` documents the vocabulary's structured keys."""
    home, status = _run(make_routine, scripted,
                        [HALF_EDIT, READ, finish(summary="documented")])
    assert status == "ok"
    doc = health_events_module.__doc__ or ""
    undocumented = [key for key in _rows(home)[0] if key not in COMMON_KEYS and key not in doc]
    assert not undocumented, (
        f"wrong_turn_detected writes {sorted(undocumented)}, which the health-events "
        f"vocabulary documents nowhere")


# --- the specimen is BOUNDED, screened, and not a second renderer ------------------------


def test_the_specimen_reuses_the_engines_one_renderer(make_routine):
    """One canonical rendering or none: a second renderer would drift from the string the
    reminder gate, the rule triggers and the recall overlap all match against."""
    assert wrongturn.specimen(HALF_EDIT) == canon(HALF_EDIT) == HALF_EDIT_LINE


def test_a_long_action_is_capped_where_the_record_pays_for_it():
    """`canon` is untruncated on purpose — it is a MATCH TARGET, and truncating it would change
    what a regex can see. The cap belongs to the record, which keeps every byte forever."""
    long_action = {"kind": "util", "name": "code-search", "args": ["x" * 900]}
    assert len(canon(long_action)) > 200, "the renderer itself must stay untruncated"
    assert len(wrongturn.specimen(long_action)) == 200


def test_a_non_object_candidate_renders_nothing():
    """The unit form of the absent-field case: no action, no specimen, no null."""
    assert wrongturn.specimen(None) is None
    assert wrongturn.specimen("prose that never parsed") is None


def test_a_credential_in_the_rejected_action_is_screened_out():
    """This row outlives the run directory, so an unscreened specimen is a credential kept
    forever. `screened_canon` screens BEFORE it caps, so a marker is never cut in half."""
    name, value = "FAU_PASSWORD", "synthetic-pw-7c41de90"
    secrets.set_secret(name, value)
    commandscreen.reset()
    try:
        line = wrongturn.specimen(
            {"kind": "util", "name": "web-request", "args": [f"https://u:{value}@h/x"]})
        assert value not in line, line
        assert redaction(name) in line, line
    finally:
        commandscreen.reset()
