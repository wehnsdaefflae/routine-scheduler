"""A blocking question renders ONE full answer form, in the pinned panel, and its one-click buttons
where the reader is: inline, in the chat and in a run's transcript (R132)."""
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
        "quick strip, never a second full form")
    blocking = body[body.index('p.mode !== "deferred"'):]
    blocking = blocking[:blocking.index("\n    }\n")]   # up to the deferred full form
    assert "quick: true" in blocking, (
        f"{where}: the blocking branch must render the one-click strip (answerForm "
        "quick: true) — without it an approval has no buttons where the user reads")
    assert "placeholder" not in blocking, (
        f"{where}: the blocking branch must not build a free-text form — the pinned panel "
        "owns the one full form")


def test_chat_inline_blocking_is_quick_strip_only():
    _blocking_branch_is_quick_only(_SHARED, "inline-questions.js questionControls")
    assert "questionControls(p)" in _body("views/conversations/chat.js", "questionInline")


def test_transcript_inline_blocking_is_quick_strip_only():
    _blocking_branch_is_quick_only(_SHARED, "inline-questions.js questionControls")
    rows = (STATIC / "components/transcript/question-rows.js").read_text(encoding="utf-8")
    assert "questionControls(ev.payload)" in rows and "answerForm" not in rows


def test_answerform_quick_mode_drops_the_free_text_row():
    """Quick mode is buttons-only by COMPOSITION: the answer row, which holds the field, the send
    and the ask-back, is put into the surface's body only when the form is not quick, so a quick
    strip has no component to grow a second full form from."""
    composed = (STATIC / "components" / "decisions" / "answer-surface.js").read_text(encoding="utf-8")
    assert "if (!quick) {" in composed, (
        "answer-surface.js must compose the answer row only for a form that is not quick")
    assert 'body.push("answer-row")' in composed, (
        "the field/send/ask-back row must be the part that `quick` omits")
    form = (STATIC / "components" / "decisions" / "answer-form.js").read_text(encoding="utf-8")
    assert "askBack: askBack && !quick" in form, (
        "answer-form.js quick mode must omit the ask-back button")
