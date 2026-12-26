"""F264 + R132: a blocking question renders ONE full answer form, and its buttons in view."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "static"


def _body(path: str, func: str) -> str:
    text = (STATIC / path).read_text(encoding="utf-8")
    m = re.search(r"function " + func + r"\(p\)\s*\{(.*?)\n  \}", text, re.DOTALL)
    assert m, f"{func}(p) not found in {path} — did it move/rename?"
    return m.group(1)


#: The one place an inline question gets its controls, for the transcript and the chat alike.
_SHARED = _body("components/decisions/inline-questions.js", "questionControls")


def _blocking_branch_is_quick_only(body: str, where: str) -> None:
    # The non-deferred (blocking) branch must exist and build ONLY the quick strip.
    assert 'p.mode !== "deferred"' in body, (
        f"{where} must branch on deferred vs blocking mode — a blocking question gets the "
        "quick strip, never a second full form (F264)")
    blocking = body[body.index('p.mode !== "deferred"'):]
    blocking = blocking[:blocking.index("\n    }\n")]   # up to the deferred full form
    assert "quick: true" in blocking, (
        f"{where}: the blocking branch must render the one-click strip (answerForm "
        "quick: true) — without it an approval has no buttons where the user reads (R132)")
    assert "placeholder" not in blocking, (
        f"{where}: the blocking branch must not build a free-text form — the pinned panel "
        "owns the one full form (F264)")


def test_chat_inline_blocking_is_quick_strip_only():
    _blocking_branch_is_quick_only(_SHARED, "inline-questions.js questionControls")
    assert "questionControls(p)" in _body("views/conversations/chat.js", "questionInline")


def test_transcript_inline_blocking_is_quick_strip_only():
    _blocking_branch_is_quick_only(_SHARED, "inline-questions.js questionControls")
    rows = (STATIC / "components/transcript/question-rows.js").read_text(encoding="utf-8")
    assert "questionControls(ev.payload)" in rows and "answerForm" not in rows


def test_answerform_quick_mode_drops_the_free_text_row():
    """quick mode is buttons-only by construction: no input row, no ask-back — so a quick strip
    can never grow into the duplicate full form F264 was about. Since D321 step 1 the form is
    rendered through A2UI, so the construction is a COMPOSITION rather than a DOM branch: the
    answer row (which holds the field, the send and the ask-back) is only put into the surface's
    body when the form is not quick, and the ask-back component only when it is asked for on a
    form that is not quick either — so a quick strip has no component to grow one from."""
    composed = (STATIC / "components" / "decisions" / "answer-surface.js").read_text(encoding="utf-8")
    assert "if (!quick) {" in composed, (
        "answer-surface.js must compose the answer row only for a form that is not quick")
    assert 'body.push("answer-row")' in composed, (
        "the field/send/ask-back row must be the part that `quick` omits")
    form = (STATIC / "components" / "decisions" / "answer-form.js").read_text(encoding="utf-8")
    assert "askBack: askBack && !quick" in form, (
        "answer-form.js quick mode must omit the ask-back button")
