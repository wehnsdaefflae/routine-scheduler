"""The operator's standing order of 2026-11-13: prose names the CAPABILITY, never a tool."""

from __future__ import annotations

from pathlib import Path

import pytest

from rsched.lint import documents, library, recipe, toolnames, workflows

RULE = """---
tags: [a, b, c]
effect:
  with: the run states the principle before it acts on the subject
  without: the run acts on the subject without stating the principle
  when: the routine reaches the subject this rule governs
---

# rule: a-rule — one line

The principle, stated for every routine that holds it.
"""


def test_a_recipe_naming_a_tool_is_a_note(tmp_path: Path) -> None:
    """The live-recipe half: a note, naming the tool and what to say instead."""
    (tmp_path / "main.md").write_text("# r\n\nRead the inbox with `gu mail list`.\n")
    notes = [n for n in recipe.recipe_notes(tmp_path) if "names the tool" in n]
    assert len(notes) == 1
    assert "`mail`" in notes[0]
    assert "names the CAPABILITY" in notes[0]
    assert "Rewrite this step to name the capability instead" in notes[0]
    assert "retain service/protocol names" in notes[0]
    assert "discover the tool from the live catalog" in notes[0]
    # and it is a NOTE, never a contract error: `rsched validate` must not fail for it
    assert not recipe.recipe_errors(tmp_path)


def test_the_action_call_form_counts_too(tmp_path: Path) -> None:
    """Both call forms name the tool: a shell/script `gu <name>` and the action's own."""
    (tmp_path / "main.md").write_text('# r\n\nCall `util name=["translate"]` for the text.\n')
    notes = [n for n in recipe.recipe_notes(tmp_path) if "names the tool" in n]
    assert len(notes) == 1 and "`translate`" in notes[0]


def test_a_tool_word_in_prose_is_not_a_finding(tmp_path: Path) -> None:
    """The narrowness that keeps the check alive: only a CALL names a tool."""
    (tmp_path / "main.md").write_text(
        "# r\n\nCheck the mail account, read the git history, open the browser.\n"
        "Use whatever reaches the mailbox.\n")
    assert not [n for n in recipe.recipe_notes(tmp_path) if "names the tool" in n]


def test_asking_the_catalog_what_exists_is_not_naming_a_tool(tmp_path: Path) -> None:
    """The one false positive the live fleet produced, pinned."""
    (tmp_path / "main.md").write_text(
        "# r\n\nRun `util name=list` for the catalog, or `util name=search` to find one "
        "by need.\n")
    assert not [n for n in recipe.recipe_notes(tmp_path) if "names the tool" in n]


def test_a_library_rule_naming_a_tool_fails_the_lint() -> None:
    """The library half: a breach FAILS, because nothing the library holds breaches today."""
    clean = documents.lint_rule_text(RULE, filename="a-rule.md")
    assert not clean, clean
    breach = documents.lint_rule_text(
        RULE.replace("The principle, stated", "Send it with `gu mail send`. Stated"),
        filename="a-rule.md")
    assert [p for p in breach if "names the tool `mail`" in p], breach


def test_a_permission_and_a_playbook_are_held_to_it_too() -> None:
    """All three library text kinds, so a tool name cannot simply move next door."""
    perm = """---
requires: {}
effect:
  with: it can
  without: it cannot
  when: always
---

# permission: a-perm — what it allows

Fetch the page with `gu web-request`.
"""
    found = documents.lint_permission_text(perm, filename="a-perm.md")
    assert [p for p in found if "names the tool `web-request`" in p], found
    play = """---
slug: a-play
when: one line
tags: [x]
---

# A playbook

## Instructions

Render it with `gu doc`.
"""
    found = documents.lint_playbook_text(play, filename="a-play/MAIN.md")
    assert [p for p in found if "names the tool `doc`" in p], found


def test_the_live_library_is_clean_so_the_check_can_be_fatal() -> None:
    """The measurement the severity rests on, held as a test."""
    home = Path("/home/mark/.local/share/routine-scheduler-libraries")
    if not home.is_dir():  # the library is not part of the repo's own test fixtures
        return
    offenders = {name: [p for p in problems if "names the tool" in p]
                 for name, problems in library.lint_all(home).items()}
    assert not {k: v for k, v in offenders.items() if v}


def test_a_workflow_pattern_is_held_to_it_because_it_becomes_a_recipe() -> None:
    """The half 0.540.0 missed: a WORKFLOW's prose is what create_routine materializes."""
    home = Path("/home/mark/.local/share/routine-scheduler-libraries")
    src_path = home / "workflows" / "general-task.py"
    if not src_path.is_file():  # the library is not part of the repo's own test fixtures
        return
    rules = [p.stem for p in (home / "rules").glob("*.md")]
    clean = src_path.read_text()
    assert workflows.lint_workflow_py(clean, filename="general-task.py",
                                 rule_slugs=rules) == []
    breached = clean + "\n# Fetch the listing with `gu web-request` first.\n"
    found = workflows.lint_workflow_py(breached, filename="general-task.py", rule_slugs=rules)
    assert [p for p in found if "names the tool `web-request`" in p], found


# Subject excerpts from the actual recipes, not exemptions keyed by their routine names.
REVIEW_SUBJECT = """The concrete miss: `yt-fetch` was deleted despite its reuse value.
`video-extract` — which already extracts audio/frames/keyframes — owns its
subject exactly. The right verdict was `gu video-extract fetch URL`, one entry either way.
"""
SYNC_SUBJECT = """Publish this instance's library repository.
1. Export: `gu rsched export /home/mark/.local/share/routine-scheduler-libraries --json`.
2. Sync: `gu git sync /home/mark/.local/share/routine-scheduler-libraries --json`.
   Inspect: `gu git inspect /home/mark/.local/share/routine-scheduler-libraries --json`.

A BULK prune — dozens of files, or a whole routine's directory — is a finding: look with
  `gu git inspect` before syncing.
A landed push requires `gu git sync` to report `pushed: true`.
"""


@pytest.mark.parametrize("body", [
    REVIEW_SUBJECT, SYNC_SUBJECT,
    "Review the catalog entry `gu mail` before deciding whether to retire it.",
    'Audit the library util `util name=["translate"]` for overlap.',
    "Sync `gu git sync ~/.local/share/routine-scheduler-libraries`.",
])
def test_library_subject_names_are_accepted_without_a_routine_allowlist(tmp_path, body):
    # Also hold the shared library-lint half: the subject may be named in library prose.
    assert not documents.lint_rule_text(RULE + "\n" + body, filename="a-rule.md")
    (tmp_path / "main.md").write_text("# Renamed library worker\n\n" + body)
    assert not [n for n in recipe.recipe_notes(tmp_path) if "names the tool" in n]


@pytest.mark.parametrize(("body", "tool"), [
    ("Review the global utils catalog with `gu mail list`.", "mail"),
    ("Audit the library with `util name=translate`.", "translate"),
    ("Review the catalog entry `gu mail list` to read the inbox.", "mail"),
    ('Audit the library util `util name=["translate"] args=["text"]`.', "translate"),
    ("The correct verdict was `gu mail send`.", "mail"),
    ("Run `gu git sync /home/mark/project --json`.", "git"),
    ("Run `gu rsched export /home/mark/backup --json`.", "rsched"),
    ("Run `gu git sync /home/mark/.local/share/routine-scheduler-libraries-copy`.", "git"),
    ("Run `gu git sync /home/mark/.local/share/routine-scheduler-libraries/project`.", "git"),
    ("The library needs `gu doc render` and `gu lint`.", "doc"),
])
def test_tooling_prose_is_not_a_blanket_exemption(body, tool):
    # Neither a maintenance topic nor either accepted routine's filename grants immunity.
    for filename in ("global-utils-review/main.md", "library-sync/main.md", "a-rule.md"):
        found = toolnames.tool_names(body, filename=filename, subject="library prose")
        assert any(f"names the tool `{tool}`" in p for p in found), found
    found = documents.lint_rule_text(RULE + "\n" + body, filename="a-rule.md")
    assert any(f"names the tool `{tool}`" in p for p in found), found


@pytest.mark.parametrize(("subject", "implementation", "tool"), [
    ("Review the catalog entry `gu mail`.", "Read the inbox with `gu mail list`.", "mail"),
    (REVIEW_SUBJECT, "Fetch today's clip with `gu video-extract fetch URL`.", "video-extract"),
    (SYNC_SUBJECT, "Run `gu git sync /home/mark/project`.", "git"),
    (SYNC_SUBJECT, "Export the other project with `gu rsched export /tmp/backup`.", "rsched"),
    (SYNC_SUBJECT, "Read the inbox with `gu mail list`.", "mail"),
    (SYNC_SUBJECT, "For the other project, look with `gu git inspect`.", "git"),
    (SYNC_SUBJECT, "The other project requires `gu git sync`.", "git"),
    (SYNC_SUBJECT, "A landed push requires `gu rsched export`.", "rsched"),
    (SYNC_SUBJECT, 'Export the backup with `util name=["rsched"]`.', "rsched"),
    ("Review the catalog entry `util name=translate`.",
     "Translate this message with `util name=translate`.", "translate"),
])
def test_a_subject_occurrence_does_not_hide_an_implementation_call(subject, implementation, tool):
    body = subject + " " + implementation
    found = toolnames.tool_names(body, filename="main.md", subject="a recipe")
    assert len(found) == 1 and f"names the tool `{tool}`" in found[0], found
    found = documents.lint_rule_text(RULE + "\n" + body, filename="a-rule.md")
    assert any(f"names the tool `{tool}`" in p for p in found), found


# ── the ratchet under the note half (R4230) ──────────────────────────────────────────────

def _recipe(tmp_path: Path, body: str) -> Path:
    (tmp_path / "main.md").write_text(body, encoding="utf-8")
    return tmp_path


def test_a_recipe_the_baseline_does_not_name_may_carry_no_tool_name(tmp_path, monkeypatch):
    """The floor the note half never had: a recipe nobody exempted breaches on its FIRST tool
    name, so the order binds every recipe instead of only the ones nobody checked."""
    monkeypatch.setattr(recipe, "TOOL_NAME_BASELINE", {})
    d = _recipe(tmp_path, "# r\n\nRead the inbox with `gu mail list`.\n")
    found = recipe.tool_name_breaches("newcomer", d)
    assert len(found) == 1
    assert "names the tool `mail`" in found[0]
    assert "over the tool-name baseline: 1 findings, 0 allowed" in found[0]


def test_an_exempt_recipe_keeps_what_it_has_and_may_not_gain_one(tmp_path, monkeypatch):
    """Over the bar nobody may GROW — the `size_ratchet.json` shape, for the same reason: a
    standard everything violates is enforced by freezing the arrears, not by a flat check that
    gets switched off in a week."""
    monkeypatch.setattr(recipe, "TOOL_NAME_BASELINE", {"legacy": 1})
    at_bar = _recipe(tmp_path, "# r\n\nRead the inbox with `gu mail list`.\n")
    assert recipe.tool_name_breaches("legacy", at_bar) == []
    over = _recipe(tmp_path, "# r\n\nRead with `gu mail list`, send with `gu zulip send`.\n")
    found = recipe.tool_name_breaches("legacy", over)
    assert len(found) == 1 and "2 findings, 1 allowed" in found[0]


def test_a_cleaned_recipe_loses_its_exemption_rather_than_banking_it(tmp_path, monkeypatch):
    """Shrinking is ONE-WAY. Without this the ratchet is an allowlist: a routine rewritten
    clean would keep a spent exemption and could re-acquire a tool name for free."""
    monkeypatch.setattr(recipe, "TOOL_NAME_BASELINE", {"legacy": 2})
    clean = _recipe(tmp_path, "# r\n\nRead the inbox; the capability is mail.\n")
    [found] = recipe.tool_name_breaches("legacy", clean)
    assert "still allows legacy 2 findings and its recipe now has 0" in found
    assert "recipe.TOOL_NAME_BASELINE" in found


def test_the_baseline_is_empty_because_the_fleet_measured_clean(tmp_path):
    """The arrears this ratchet was built to freeze are GONE: measured over the live fleet,
    every one of the thirteen recipes that justified the note half has been rewritten. An
    entry added later is a decision about that routine's prose, so the emptiness is pinned —
    a future entry has to be deliberate."""
    assert recipe.TOOL_NAME_BASELINE == {}
    clean = _recipe(tmp_path, "# r\n\nThe capability is mail; discover the tool from the "
                              "catalog.\n")
    assert recipe.tool_name_breaches("anyone", clean) == []


def test_the_note_half_is_untouched_by_the_ratchet(tmp_path):
    """The two halves answer different questions and must not be welded: `recipe_notes` still
    reports the finding as a NOTE whatever the baseline says, so a reader of `rsched validate`
    sees what is wrong even for a recipe that is within its arrears."""
    d = _recipe(tmp_path, "# r\n\nRead the inbox with `gu mail list`.\n")
    assert [n for n in recipe.recipe_notes(d) if "names the tool" in n]
    assert not recipe.recipe_errors(d)
