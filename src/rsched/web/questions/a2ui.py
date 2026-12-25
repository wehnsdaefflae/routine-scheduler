"""One open decision as an A2UI surface: the `createSurface` message, and the route serving it.

It is served as the MESSAGE an agent would stream, so the renderer cannot tell the console's
surface from a routine's own. The shape follows the record: no options means no picker, no default
means no modal. Nothing here answers — the submit is an agent EVENT the console posts to the one
answer route — and the data model carries the answer in progress (`/picked`, `/text`), which the
renderer writes and the event's context reads back.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from rsched.readmodels.decisions.catalog import find_question

router = APIRouter()

#: The Basic Catalog, as the spec publishes it — what every component below resolves against.
BASIC_CATALOG_ID = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json"

#: Above this many options the picker offers a filter. Below it, a filter is one more control
#: between the reader and a decision he can already see whole.
FILTER_FROM = 6


def _components(question: dict) -> list[dict]:
    """One decision's components, in the order a reader meets them — a flat list whose entries
    name their children by id, as the protocol requires.
    """
    options = [o for o in (question.get("options") or []) if str(o).strip()]
    body: list[str] = ["heading", "ask"]
    if options:
        body.append("pick")
    body += ["text", "controls"]

    components: list[dict] = [
        {"id": "root", "component": "Card", "child": "body"},
        {"id": "body", "component": "Column", "children": body},
        {"id": "heading", "component": "Text", "variant": "heading",
         "text": {"@call": "formatString",
                  "args": {"value": "${/routine} is asking"}}},
        {"id": "ask", "component": "Text", "text": {"@path": "/question"}},
    ]

    if options:
        components.append({
            "id": "pick", "component": "ChoicePicker",
            "label": "Pick one",
            "variant": "mutuallyExclusive",
            "displayStyle": "chips",
            "filterable": len(options) >= FILTER_FROM,
            "options": [{"value": str(o), "label": str(o)} for o in options],
            "value": {"@path": "/picked"},
        })

    components += [
        # The typed answer is REQUIRED only when there is nothing to pick: with options present,
        # a chip alone is a complete answer and demanding prose would make the picker decorative.
        {"id": "text", "component": "TextField",
         "label": "In your own words" if options else "Your answer",
         "variant": "longText",
         "placeholder": "…",
         "value": {"@path": "/text"},
         **({} if options else {"@checks": [
             {"condition": {"@call": "required", "args": {"value": {"@path": "/text"}}},
              "message": "an answer is needed"}]}),
         },
        {"id": "controls", "component": "Row", "children": (
            ["send", "without"] if question.get("default") else ["send"])},
        {"id": "send", "component": "Button", "variant": "primary", "child": "send_label",
         "action": {"event": {
             "name": "answer_decision",
             "userMessage": {"@call": "formatString",
                             "args": {"value": "Answered ${/qid}"}},
             "context": {"qid": {"@path": "/qid"},
                         "picked": {"@path": "/picked"},
                         "text": {"@path": "/text"}}}}},
        {"id": "send_label", "component": "Text", "text": "Send answer"},
    ]

    if question.get("default"):
        # What happens without an answer matters only while deciding whether to answer now.
        components += [
            {"id": "without", "component": "Modal",
             "trigger": "without_trigger", "content": "without_body"},
            {"id": "without_trigger", "component": "Button", "variant": "borderless",
             "child": "without_label"},
            {"id": "without_label", "component": "Text", "text": "without an answer?"},
            {"id": "without_body", "component": "Column",
             "children": ["without_head", "without_text"]},
            {"id": "without_head", "component": "Text", "variant": "subheading",
             "text": "If you do not answer"},
            {"id": "without_text", "component": "Text", "text": {"@path": "/default"}},
        ]

    return components


def decision_surface(question: dict) -> dict:
    """The `createSurface` message for one decision row. A missing field composes a smaller
    surface, never a broken one.
    """
    qid = str(question.get("qid") or "")
    return {
        "version": "1.0",
        "createSurface": {
            "surfaceId": f"decision:{qid}",
            "catalogId": BASIC_CATALOG_ID,
            "metadata": {"qid": qid, "routine": question.get("routine") or ""},
            "dataModel": {
                "qid": qid,
                "question": str(question.get("question") or ""),
                "routine": str(question.get("routine") or "a routine"),
                "default": str(question.get("default") or ""),
                # The answer in progress. Present and empty rather than absent, so the first
                # resolution of a bound input reads "" instead of undefined and the field is not
                # drawn as a loading state for one frame.
                "picked": [],
                "text": "",
            },
            "components": _components(question),
        },
    }


@router.get("/questions/{qid}/a2ui")
def decision_as_a2ui(request: Request, qid: str) -> dict:
    """The surface for one decision; 404 when no record carries the qid."""
    match = find_question(request.app.state.server, qid)
    if match is None:
        raise HTTPException(404, f"no question {qid!r}")
    return decision_surface(match)
