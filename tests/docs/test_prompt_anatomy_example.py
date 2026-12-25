"""§5 of docs/prompt-anatomy.md calls itself a FULL VERBATIM EXAMPLE — this makes it one (F672)."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

from rsched.engine.actions.kindsurface import schema_for_kinds
from rsched.engine.actions.schema.kindprose import KIND_PROSE

DOC = Path(__file__).resolve().parents[2] / "docs" / "prompt-anatomy.md"
TEXT = DOC.read_text(encoding="utf-8")

#: The two placeholders the composer substitutes per routine (`engine/prompt/harness.py`): the
#: util-approval sentence (one of three, by the routine's confirm dial) and the ask_user
#: timeout in minutes. A bullet carrying one is checked segment-wise around it — the engine's
#: own words are pinned, the routine-specific value is not.
_PLACEHOLDERS = ("{util_confirm}", "{ask_timeout_min}", "{ask_options_max}")

#: `script` is the one kind with no bullet by design — its gloss sits in CAPABILITIES, beside
#: the routine's own scripts (see KIND_PROSE's own comment).
_NO_BULLET = {"script"}


def _fence() -> str:
    """The quoted system prompt of §5.1 — the first fenced block after its header."""
    section = TEXT[TEXT.index("### 5.1 System prompt"):TEXT.index("### 5.2")]
    parts = section.split("```")
    assert len(parts) >= 3, "§5.1 no longer contains a fenced block"
    return parts[1]


def _schema_dump() -> tuple[str, dict]:
    """The `# ACTION SCHEMA` JSON inside the §5.1 fence, as written and as parsed."""
    fence = _fence()
    head = "# ACTION SCHEMA (your every reply matches this)\n"
    start = fence.index(head) + len(head)
    end = fence.index("\n# EXAMPLE of a valid reply", start)
    raw = fence[start:end]
    return raw, json.loads(raw)


def _contains_around_placeholders(haystack: str, prose: str) -> bool:
    """`prose` appears in `haystack`, allowing any value where a placeholder sits."""
    pattern = prose
    for ph in _PLACEHOLDERS:
        pattern = pattern.replace(ph, "\x00")
    segments = pattern.split("\x00")
    pos = 0
    for seg in segments:
        if not seg:
            continue
        found = haystack.find(seg, pos)
        if found < 0:
            return False
        pos = found + len(seg)
    return True


def test_the_rest_of_section_5_quotes_the_engine_verbatim_too():
    """§5.1's dump is held byte-for-byte above — this holds the REST of the section, which
    quotes the other three things a run reads: its kickoff (§5.2), the tail every ordinary
    turn carries (§5.3) and the conditional tails near the end (§5.4).
    """
    from rsched.engine.budgets.turnwindow import converge

    section = TEXT[TEXT.index("### 5.2"):TEXT.index("## Command-output previews")]

    # the kickoff: its own composer, with the run id substituted
    from rsched.engine.prompt.composer import kickoff_message

    kickoff = kickoff_message(SimpleNamespace(run_id="job-radar:20260712-070000"))
    assert kickoff in section, "§5.2's kickoff is no longer composer.kickoff_message"
    # …and EVERY copy of it in the document, not just this section's. Found while proving this
    # test red: perturbing "the kickoff quote" hit line 187 instead of §5.2's at 1285 and the
    # test passed — the doc quotes the kickoff TWICE, and a pin on one copy leaves the other
    # free to drift, which is the same one-of-four-parts gap this test exists to close.
    begins = [ln for ln in TEXT.splitlines() if ln.startswith("Begin run ")]
    assert len(begins) >= 2, begins        # both the earlier walk-through and §5.2
    for ln in begins:
        assert ln.strip() == kickoff.strip(), f"a kickoff quote drifted: {ln[:120]!r}"

    # the ONE-SHOT util pointer that rides it (engine/loop/construct.build_util_reminder), for the
    # routine §5.1's preamble describes: `write_util` granted, confirm always
    from rsched.engine.loop.construct import build_util_reminder

    stand_in = SimpleNamespace(allowed_tools=None, grants=SimpleNamespace(
        allows_kind=lambda kind: kind == "write_util",
        needs_confirm=lambda creating=False: True))
    assert build_util_reminder(stand_in).strip() in section, \
        "§5.2's util reminder is no longer construct.build_util_reminder's"

    # the wind-down tail: its warning text is the caller's, the rest is converge()'s own
    warn = converge("W")
    for part in warn.replace("[BUDGET: W — ", "").strip(" ]\n").split(" — "):
        assert part in section, f"§5.4 no longer quotes converge(): {part!r}"

    # …and the two per-turn tails, whose values vary but whose shapes do not
    for shape in ("[BUDGET LEFT: ", "[history: earlier turns are archived under ",
                  "read_file the index and the relevant files before relying on memory.]",
                  "OBSERVATION (write_file): wrote "):
        assert shape in section, f"§5.3/5.4 no longer quotes {shape!r}"


def test_the_quoted_bullets_are_the_composer_s_own_prose():
    """Every bullet the example's kind set earns is in the fence, word for word."""
    fence = _fence()
    kinds = set(_schema_dump()[1]["properties"]["kind"]["enum"])
    checked = 0
    for covers, prose in KIND_PROSE:
        if not kinds & set(covers):
            continue
        checked += 1
        assert _contains_around_placeholders(fence, prose), (
            f"docs/prompt-anatomy.md §5.1 quotes the {covers[0]!r} bullet in wording the "
            f"composer no longer emits. Re-render the block from "
            f"kindprose.kind_bullets() rather than editing it by hand:\n\n{prose}")
    assert checked >= 10, f"only {checked} bullets were checked — has §5.1's kind set shrunk?"


def test_no_bullet_quotes_a_kind_the_example_cannot_emit():
    """§5 is a PROJECTION, so an absent bullet is legitimate — a PRESENT one for an absent
    kind is not. The doc carried `goal` and `list_models` bullets while its own schema enum
    omitted both: the section disagreed with itself about the routine it portrays."""
    fence = _fence()
    kinds = set(_schema_dump()[1]["properties"]["kind"]["enum"])
    leads = {m.group(1) for m in re.finditer(r"^- ([a-z_]+)[ :/]", fence, re.MULTILINE)}
    bulleted = {k for covers, _ in KIND_PROSE for k in covers}
    stray = {lead for lead in leads if lead in bulleted and lead not in kinds}
    assert not stray, (
        f"§5.1 quotes bullets for kinds its own ACTION SCHEMA enum omits: {sorted(stray)}. "
        "Both halves must be rendered for ONE kind set.")


def test_the_quoted_schema_is_the_projection_byte_for_byte():
    """The dump is `schema_for_kinds` for the example's kinds, serialised the way the composer
    serialises it (`indent=1`, ASCII-escaped). Nine fields and eight descriptions had gone
    stale behind a hand-maintained copy."""
    raw, shown = _schema_dump()
    kinds = shown["properties"]["kind"]["enum"]
    # The fence carries no reminder standing instruction, so the example routine's reminders
    # capability is off — the projection drops `remind`/`remind_feedback` with it.
    assert "Label every hold with" not in _fence(), (
        "§5.1 now quotes the reminder standing instruction — render the dump with "
        "schema_for_kinds(..., reminders=True) and update this test's expectation")
    expected = json.dumps(schema_for_kinds(kinds, reminders=False), indent=1,
                          ensure_ascii=False)
    assert raw.strip() == expected.strip(), (
        "docs/prompt-anatomy.md §5.1's ACTION SCHEMA block is not the projection for its own "
        "`kind` enum. Re-render it: json.dumps(schema_for_kinds(<enum>, reminders=False), "
        "indent=1, ensure_ascii=False)")


def test_every_kind_in_the_example_has_its_bullet_or_is_the_known_exception():
    """A kind the example's schema carries is a kind the run can emit, so the harness owes it
    a bullet. `script` is the documented exception (its gloss lives in CAPABILITIES)."""
    kinds = set(_schema_dump()[1]["properties"]["kind"]["enum"])
    bulleted = {k for covers, _ in KIND_PROSE for k in covers}
    assert not (kinds - bulleted - _NO_BULLET), (
        f"kinds in §5.1's schema with no bullet in KIND_PROSE: "
        f"{sorted(kinds - bulleted - _NO_BULLET)}")
