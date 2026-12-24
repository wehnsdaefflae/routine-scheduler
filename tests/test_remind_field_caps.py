"""A cap a run can only learn by being refused (F680), and the one cap that no longer refuses: an over-long `remind.description` is CLIPPED and the author told, because the field rides the action at no turn cost and a refusal charged exactly the turn it exists to avoid (D329)."""

from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.reminders import remindfields
from rsched.reminders import reminder_checks as checks
from rsched.reminders.reminder_checks import MAX_DESCRIPTION_CHARS, MAX_REGEX_CHARS


def _props() -> dict:
    return ACTION_SCHEMA["properties"]["remind"]["properties"]


def test_the_regex_field_states_its_cap():
    text = _props()["regex"]["description"]
    assert str(MAX_REGEX_CHARS) in text, text


def test_the_description_field_states_its_cap():
    text = _props()["description"]["description"]
    assert str(MAX_DESCRIPTION_CHARS) in text, text


def test_the_stated_caps_are_the_enforced_ones():
    """The numbers are interpolated, never retyped: a documented cap that drifts from the
    enforced one is the same defect with a different number."""
    from rsched.engine.actions.schema import schema_remind

    assert f"{MAX_REGEX_CHARS} characters" in schema_remind.REMIND_FIELD[
        "properties"]["regex"]["description"]
    assert f"{MAX_DESCRIPTION_CHARS} characters" in schema_remind.REMIND_FIELD[
        "properties"]["description"]["description"]


def test_every_capped_remind_field_says_so():
    """The guard against the next cap added without its wording: a field whose write path
    enforces a length must name it. Extend the mapping when a cap is added."""
    capped = {"regex": MAX_REGEX_CHARS, "description": MAX_DESCRIPTION_CHARS}
    missing = [name for name, cap in capped.items()
               if str(cap) not in _props()[name]["description"]]
    assert not missing, (
        f"remind fields enforcing a cap the schema does not state: {missing} — a run can only "
        f"learn such a limit by being refused by it, which costs it a turn")


def test_the_id_field_says_what_shape_an_id_has():
    """`remind.id` is refused unless it matches `reminders.ID_RE`, and a run that invents an id
    learns that the same expensive way."""
    assert "rem-" in _props()["id"]["description"]


def _over_cap(tail: str = "and THIS last sentence is the part that gets cut.") -> str:
    return "y" * MAX_DESCRIPTION_CHARS + tail


def test_an_over_long_description_is_clipped_to_the_cap():
    """The cap stands — a hold shows its caution in a scarce moment — so what is stored is the
    first MAX_DESCRIPTION_CHARS and nothing longer."""
    clipped = checks.clip_description(_over_cap())
    assert len(clipped) == MAX_DESCRIPTION_CHARS
    assert clipped == "y" * MAX_DESCRIPTION_CHARS


def test_a_description_within_the_cap_is_stored_unchanged():
    assert checks.clip_description("a short caution") == "a short caution"
    assert checks.clip_notice("a short caution") == ""
    assert checks.clip_notice("x" * MAX_DESCRIPTION_CHARS) == ""


def test_the_clip_notice_quotes_the_tail_that_did_not_reach_the_store():
    """The author keeps its turn, so the notice is the only place it learns which sentence the
    store does not hold — naming the count alone says 'too long' and nothing else."""
    tail = "and THIS last sentence is the part that gets cut."
    notice = checks.clip_notice(_over_cap(tail))
    assert f"{MAX_DESCRIPTION_CHARS + len(tail)} characters" in notice
    assert f"kept the first {MAX_DESCRIPTION_CHARS}" in notice
    assert tail in notice
    assert f"other {len(tail)} characters" in notice
    assert "not refused" in notice


def test_the_engine_does_not_refuse_an_over_long_description():
    """D329, the operator's answer: the rider never costs the turn it rode on. This is the
    whole point of the item — the same text that refuses a stored record passes here."""
    action = {"say": "s", "kind": "do_nothing",
              "remind": {"op": "add", "regex": "^shell: rm ", "description": _over_cap()}}
    assert remindfields.field_problems(action, None) == []


def test_a_record_already_on_disk_is_still_refused_past_the_cap():
    """The library linter reads records, not actions: it has no turn to save and no author to
    tell, and a caution stored past the cap reaches every routine holding it."""
    problem = checks.description_problem(_over_cap())
    assert problem and f"at most {MAX_DESCRIPTION_CHARS}" in problem
    assert checks.description_problem(_over_cap(), cap=False) is None


def test_the_op_is_applied_with_the_clipped_caution_and_the_notice_rides_it():
    """Both halves in one claim: what the applier receives is the CUT text (so the store can
    never hold the whole of it), and the notice is returned beside the op's own note."""
    seen: list[dict] = []

    def apply(loop, op, poll_s):
        seen.append(op)
        return "added rem-x"

    op = {"op": "add", "regex": "^shell: rm ", "description": _over_cap()}
    notes = remindfields.apply_clipped(None, op, 0.0, apply)
    assert len(seen) == 1
    assert seen[0]["description"] == "y" * MAX_DESCRIPTION_CHARS
    assert seen[0]["regex"] == "^shell: rm "          # the rest of the op is untouched
    assert notes[0] == "added rem-x"
    assert "kept the first" in notes[1]


def test_a_run_authoring_an_over_long_caution_keeps_its_turn(make_routine, scripted):
    """The predicate the decision is judged by, through the real engine: the action carrying a
    >400-character description COMPLETES (its own observation is there and its file was
    written), the clipped notice rides that observation, the store holds the cut caution, and
    no validation refusal is recorded for the turn. Before this, the whole action was discarded
    and the run re-composed from memory — the commonest schema refusal in the fleet."""
    from helpers import prompt_text, server_for, set_capabilities
    from rsched.engine.loop.runtime import run_routine
    from rsched.reminders import reminders as store
    from rsched.runs.transcript import read_events
    from scripted_endpoint import finish, write_file
    from scripted_run import TS

    d = make_routine(slug="remclip")
    set_capabilities(d, reminders="local")
    tail = "and THIS last sentence is the part that gets cut."
    ep = scripted([{**write_file("state/kept.txt", content="kept"),
                    "remind": {"op": "add", "regex": "^shell: rm ",
                               "description": _over_cap(tail)}},
                   finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")

    assert (d / "state" / "kept.txt").read_text(encoding="utf-8") == "kept"   # the action RAN
    errors = [e for e in events if e["type"] == "error"
              and "remind.description" in str(e["payload"].get("message") or "")]
    assert errors == []                                   # nothing was refused over the rider
    stored, _ = store.load_local(d)
    assert len(stored) == 1
    assert stored[0].description == "y" * MAX_DESCRIPTION_CHARS
    shown = prompt_text(ep)
    assert "kept the first" in shown and tail in shown    # the author was told what was cut
    assert status == "ok"


def test_an_op_within_the_cap_is_applied_untouched_and_rides_no_notice():
    """The layer's licence to say anything at all is that it fires only on a real clip."""
    seen: list[dict] = []

    def apply(loop, op, poll_s):
        seen.append(op)
        return "added rem-y"

    op = {"op": "add", "regex": "^shell: rm ", "description": "short"}
    assert remindfields.apply_clipped(None, op, 0.0, apply) == ["added rem-y"]
    assert seen == [op]
