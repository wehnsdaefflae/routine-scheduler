"""A decision composed as an A2UI surface: a valid v1.0 `createSurface` whose every component is
in the renderer's catalog, whose shape follows the record and whose submit is an agent event."""

from __future__ import annotations

import pytest

from rsched.core.paths import atomic_write_json
from rsched.web.questions import a2ui
from servers import authed_client, make_test_server


@pytest.fixture
def client(tmp_path, make_routine):
    """A signed-in client over an instance with one routine, whose pending records the catalog
    walk finds."""
    make_routine(slug="apir")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


#: One ordinary decision: a question, options, a stated default, an asking routine.
FULL = {"qid": "q-20261124-140002-7", "question": "Which route for the renderer?",
        "options": ["a — hand-written", "b — upstream SDK"], "default": "a — hand-written",
        "routine": "scheduler-builder"}


def _by_id(surface: dict) -> dict[str, dict]:
    return {c["id"]: c for c in surface["createSurface"]["components"]}


def test_the_envelope_is_one_create_surface_message_the_store_accepts():
    """It is served as a MESSAGE, so the renderer cannot tell the console's own surface from an
    agent's streamed one."""
    surface = a2ui.decision_surface(FULL)
    assert set(surface) == {"version", "createSurface"}
    body = surface["createSurface"]
    assert body["surfaceId"] == f"decision:{FULL['qid']}"
    assert body["catalogId"] == a2ui.BASIC_CATALOG_ID
    assert "root" in _by_id(surface), "no component with id `root` — nothing would mount"


def test_every_component_is_a_basic_catalog_type():
    """A component the renderer's registry does not carry draws an error node in its place."""
    declared = {"Text", "Image", "Icon", "Video", "AudioPlayer", "Row", "Column", "List", "Card",
                "Tabs", "Modal", "Divider", "Button", "TextField", "CheckBox", "ChoicePicker",
                "Slider", "DateTimeInput"}
    used = {c["component"] for c in a2ui.decision_surface(FULL)["createSurface"]["components"]}
    assert used <= declared, f"components no catalog declares: {sorted(used - declared)}"


def test_the_options_are_a_filterable_chip_picker_not_a_row_of_buttons():
    """A button per option stops being usable around six and cannot be narrowed, so the options
    are a mutually-exclusive chip picker bound to the answer being composed."""
    pick = _by_id(a2ui.decision_surface(FULL))["pick"]
    assert pick["component"] == "ChoicePicker"
    assert pick["displayStyle"] == "chips"
    assert pick["variant"] == "mutuallyExclusive"
    assert pick["value"] == {"@path": "/picked"}
    assert [o["value"] for o in pick["options"]] == FULL["options"]


def test_a_long_option_list_offers_a_filter_and_a_short_one_does_not():
    """A filter over four options is one more control before a choice the reader can see whole."""
    many = dict(FULL, options=[f"option {n}" for n in range(a2ui.FILTER_FROM + 2)])
    few = dict(FULL, options=["a", "b"])
    assert _by_id(a2ui.decision_surface(many))["pick"]["filterable"] is True
    assert _by_id(a2ui.decision_surface(few))["pick"]["filterable"] is False


def test_what_happens_without_an_answer_is_a_modal():
    """What happens without an answer matters while deciding whether to answer now, and is
    clutter the rest of the time."""
    components = _by_id(a2ui.decision_surface(FULL))
    modal = components["without"]
    assert modal["component"] == "Modal"
    assert modal["trigger"] == "without_trigger" and modal["content"] == "without_body"
    # The default's TEXT is bound, not interpolated into the component: the data model carries
    # the decision's facts, so an updateDataModel could revise it without resending the tree.
    assert components["without_text"]["text"] == {"@path": "/default"}


def test_the_shape_follows_the_record_rather_than_a_fixed_template():
    """With no options there is no picker and the typed answer is REQUIRED, or the surface would
    offer no way to answer; with no default there is no modal."""
    bare = a2ui.decision_surface({"qid": "q-2", "question": "Say anything"})
    components = _by_id(bare)
    assert "pick" not in components, "a decision with no options drew a picker"
    assert "without" not in components, "a decision with no default drew the modal"
    assert components["text"]["@checks"], "with nothing to pick, the typed answer must be required"
    assert components["body"]["children"] == ["heading", "ask", "text", "controls"]
    # And with options the typed field is NOT required: a chip alone is a complete answer, and
    # demanding prose beside it would make the picker decorative.
    assert "@checks" not in _by_id(a2ui.decision_surface(FULL))["text"]


def test_the_submit_is_an_agent_event_carrying_the_answer_as_context():
    """The answer travels as an agent event whose context binds the pick and the text. A POST
    body composed here would be a second answer shape."""
    send = _by_id(a2ui.decision_surface(FULL))["send"]
    assert send["component"] == "Button"
    event = send["action"]["event"]
    assert event["name"] == "answer_decision"
    assert event["context"] == {"qid": {"@path": "/qid"},
                                "picked": {"@path": "/picked"},
                                "text": {"@path": "/text"}}


def test_the_data_model_carries_the_answer_in_progress_as_empty_rather_than_absent():
    """Absent, `/picked` and `/text` would resolve to undefined and draw every input as loading
    for one frame."""
    model = a2ui.decision_surface(FULL)["createSurface"]["dataModel"]
    assert model["picked"] == [] and model["text"] == ""
    assert model["question"] == FULL["question"]
    assert model["routine"] == FULL["routine"]


def test_a_record_with_nothing_in_it_still_composes_a_mountable_surface():
    """A composer that raised on a thin record would let one malformed question break its page."""
    surface = a2ui.decision_surface({})
    assert surface["createSurface"]["surfaceId"] == "decision:"
    assert "root" in _by_id(surface)
    assert surface["createSurface"]["dataModel"]["question"] == ""


def test_the_route_serves_a_real_pending_record_and_404s_an_unknown_qid(client):
    """It reads the record the Decisions page reads, so a qid that resolves there resolves here,
    and an audit decision, which is no record, does not."""
    c, tmp = client
    atomic_write_json(
        tmp / "routines" / "apir" / "questions" / "pending" / "q-a2.json",
        {"qid": "q-a2", "question": "Which route for the renderer?",
         "options": ["a — hand-written", "b — upstream SDK"], "default": "a — hand-written",
         "asked": "20260707", "mode": "deferred"})
    got = c.get("/api/questions/q-a2/a2ui")
    assert got.status_code == 200, got.text
    body = got.json()["createSurface"]
    assert body["surfaceId"] == "decision:q-a2"
    assert body["dataModel"]["question"] == "Which route for the renderer?"
    # The record's own routine reaches the heading's binding, so the surface says who is asking.
    assert body["dataModel"]["routine"] == "apir"
    assert {c2["id"] for c2 in body["components"]} >= {"root", "pick", "text", "send", "without"}
    assert c.get("/api/questions/audit:F999/a2ui").status_code == 404
