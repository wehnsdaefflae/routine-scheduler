"""The NARROW revise leg: approving a recipe-revision card buys an EDIT, not another run.

D200 resumes the proposing run with its recipe writable (`web/pending/api_recipe_revision.py` →
`runs/revise.py`); the operator approved an edit, so the leg the card arms (`leg: edit`,
`revise.NARROW`) is shaped by the ENGINE to be one:

- **what it may emit** — `LEG_KINDS` only, under the one-leg unlock (`recipe_unlocked`).
- **what it is told about the files** — a heading-and-line index of them (`file_index`, D334):
  holding no search kind, a leg editing a long recipe would otherwise range-read toward its
  anchor, and three runs in one day reached for a search capability and were refused.
- **how long** — `LEG_TURNS`, a backstop, never a pace; the reserved finish turn still applies.
- **what its finish owes** — nothing: no accounting, job checkpoint, verifier or rule assist
  (`finish_rungs.Rung.on_revise_leg`); the rules are cleared at boot, as they govern the TASK.
- **what its ending changes** — only the recipe and the leg's own record. The RUN's verdict
  stays the proposing leg's (`run_status`: status.json, usage status, health stream), the
  leg's summary is APPENDED to `result.md` (`result_text`), outcome/obligations/telemetry are
  not re-run, and its usage row is marked `usage_stream.REVISE_LEG` (spend only).

Not narrow: a D198 invitation (the target's next scheduled run also does its task) and the run
view's "editable recipe" checkbox (it carries whatever the operator typed). A narrow leg leaves
a waiting D198 invitation for that next fire.
"""

from __future__ import annotations

from pathlib import Path

from rsched.library.statemap import STAGES_DIR

#: The kinds a narrow leg may emit. `list_models` rides `actions.ALWAYS_KINDS` like everywhere.
LEG_KINDS = ("read_file", "edit_file", "write_file", "finish", "report")

#: The leg's per-window turn backstop.
LEG_TURNS = 12

#: How many index entries the leg's note carries across every file it may edit. The biggest
#: recipe in the live fleet holds 124 headings over 943 lines when this was measured, so the cap
#: is reachable; the tail is NAMED rather than dropped, so a leg can still see that it was cut.
INDEX_MAX_ENTRIES = 90


def _headings(text: str) -> list[tuple[int, str]]:
    """Every markdown heading in `text` as (line number, heading line), 1-based.

    FENCE-AWARE on purpose: recipes are full of shell and JSON fences whose comment lines
    start with `#`, and an index that offered those as headings would send the leg to the
    wrong span — which is exactly the blind hunting D334 exists to end.
    """
    out: list[tuple[int, str]] = []
    fenced = False
    for n, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        stripped = line.strip()
        if stripped.startswith("#") and stripped.lstrip("#").startswith(" "):
            out.append((n, stripped))
    return out


def file_index(routine_dir: Path) -> str:
    """The heading-and-line index of the files this leg may edit (D334).

    The leg holds no search kind, so a leg whose whole job is one anchored edit in a long
    recipe had to range-read toward its anchor — on one day three runs reached for a search
    capability or a shell grep and were refused. The STRUCTURE answers the same question and
    costs no new kind and no tool access: every heading with the line it sits on, so the one
    `read_file` the leg spends lands on the span it means to edit.

    A heading-POOR file still gets its line count, which is the other half of the answer: one
    fleet recipe carries a single heading across 278 lines, and for that file the range is the
    only orientation there is. Never raises — a leg must not lose its approved edit to an
    unreadable sibling.
    """
    files: list[Path] = []
    main = routine_dir / "main.md"
    if main.is_file():
        files.append(main)
    stages = routine_dir / STAGES_DIR
    if stages.is_dir():
        files += sorted(stages.glob("*.md"))
    blocks: list[str] = []
    left = INDEX_MAX_ENTRIES
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        total = len(text.splitlines())
        name = path.name if path.parent == routine_dir else f"{STAGES_DIR}/{path.name}"
        found = _headings(text)
        shown = found[:left] if left > 0 else []
        left -= len(shown)
        lines = [f"{name} ({total} lines)"]
        lines += [f"  {n} · {head}" for n, head in shown]
        if len(shown) < len(found):
            lines.append(f"  … and {len(found) - len(shown)} more headings in this file")
        blocks.append("\n".join(lines))
    tuning = routine_dir / "tuning.yaml"
    if tuning.is_file():
        try:
            count = len(tuning.read_text(encoding="utf-8").splitlines())
        except (OSError, UnicodeDecodeError):
            count = 0
        if count:
            blocks.append(f"tuning.yaml ({count} lines)")
    if not blocks:
        return ""
    return ("THE FILES YOU MAY EDIT, by heading and line — so one read lands on the span you "
            "mean to change rather than hunting for it:\n\n" + "\n".join(blocks))


def waiting_answers(routine_dir: Path) -> list[str]:
    """The qids whose ANSWER is sitting unconsumed in this routine's inbox.

    A narrow leg does not consume answers (`consumes_answers`), so the answer files survive it
    — and a leg told nothing about them would describe the operator's decisions as still
    awaiting him, in a summary appended to the run's result, where HE reads it.

    Read straight off the directory rather than through `messages/inbox`: this is one glob, and
    the module holding a leg's framing note should not grow an import of the drain it declines.
    """
    try:
        files = sorted((routine_dir / "inbox").glob("answer-*.json"))
    except OSError:
        return []
    return [p.stem.removeprefix("answer-") for p in files]


def answers_note(qids: list[str]) -> str:
    """What the leg is told about the answers it is NOT consuming."""
    return (f"{len(qids)} answer(s) the operator gave are WAITING in this routine's inbox "
            f"({', '.join(qids)}) — answered, not open. This leg does not consume them, so do "
            "not describe them as awaiting him: the next fresh run reads them whole, with the "
            "context it takes to act on them.")


def consumes_answers(loop) -> bool:
    """May THIS leg mark deferred answers consumed? Every leg but the narrow revise one.

    The operator's rule: *"i mean either if a non-recipe-revision leg of the run is still
    active. otherwise at the start of the next run"*. A still-working leg consumes answers as
    it always did — a blocking question answered mid-run must still unblock its own run. The
    narrow leg may act on nothing but its approved edit list, so consuming there DESTROYS the
    answer: it is marked read by the one leg structurally unable to do anything about it, and
    the next fresh run never sees it.

    Measured in one live run: it finished at 22:22, two deferred answers were consumed at
    22:39 by the revise leg that finished at 22:40, and one of them — a standing instruction
    about the deliverable's form — reached no run and no recipe.
    """
    return not active(loop)


def configure(loop, *, narrow: bool) -> None:
    """At init: mark the leg and narrow what it may emit. Called after every other widening of
    `allowed_tools` (creation kinds, `decide`), so nothing re-adds a kind behind it.
    """
    loop.revise_leg = narrow
    loop.revise_prior_status = ""
    if narrow:
        loop.allowed_tools = set(LEG_KINDS)


def active(loop) -> bool:
    """Is this loop a narrow revise leg? (`getattr`: a loop double never ran `configure`.)"""
    return bool(getattr(loop, "revise_leg", False))


def boot(loop, prior_finish: dict) -> str:
    """On the resume: keep the run's verdict, drop the task's rules, cap the window — and
    return the engine note framing the leg (in place of the follow-up note).
    """
    ctx = loop.ctx
    # no earlier finish: the leg's own status becomes the run's, and the note says "unknown"
    loop.revise_prior_status = str(prior_finish.get("status") or "")
    loop.assists = []
    budgets = ctx.budgets
    budgets.max_turns = LEG_TURNS if budgets.max_turns < 0 else min(budgets.max_turns, LEG_TURNS)
    if budgets.max_total_turns >= 0:   # the run-spanning cap must not refuse the approved edit
        budgets.max_total_turns = max(budgets.max_total_turns,
                                      ctx.budget_base_turn + budgets.max_turns)
    # …and the STRUCTURE of what it may edit (D334), because the leg holds no search kind:
    # the operator chose the index over permitting one, so it rides the note the leg already
    # reads rather than costing a kind or a tool.
    routine_dir = Path(getattr(ctx.routine, "dir", "") or ".")
    index = file_index(routine_dir)
    parts = [note(loop.revise_prior_status or "unknown")]
    # …and the answers this leg declines to consume, NAMED rather than silently withheld: its
    # summary is appended to the run's result, where calling them "awaiting him" reaches HIM.
    if waiting := waiting_answers(routine_dir):
        parts.append(answers_note(waiting))
    if index:
        parts.append(index)
    return "\n\n".join(parts)


def note(prior_status: str) -> str:
    """The leg's framing note (docs/prompt-anatomy.md pins it)."""
    return (f"this run already ENDED (status {prior_status}) and is resumed for a RECIPE "
            "REVISION only — not a follow-up. Make the edit(s) the message below approves, "
            "read each changed file back once, and finish. This leg holds only the recipe edit "
            f"kinds and a {LEG_TURNS}-turn backstop, owes no accounting and writes no records: "
            f"the run's verdict ({prior_status}) and its result stand, and your summary is "
            "appended to that result — say only what you changed.")


def run_status(loop, leg_status: str) -> str:
    """The status the RUN records for this ending: the proposing leg's, on a narrow leg."""
    return (getattr(loop, "revise_prior_status", "") or leg_status) if active(loop) else leg_status


def result_text(run_dir: Path, summary: str, leg_status: str) -> str:
    """`result.md` after a narrow leg: the run's result as it stood, plus this leg's line."""
    try:
        prior = (run_dir / "result.md").read_text(encoding="utf-8").rstrip()
    except (OSError, UnicodeDecodeError):
        prior = ""
    line = f"**Recipe revision leg** ({leg_status}): {summary.strip()}"
    return f"{prior}\n\n{line}\n" if prior else f"{line}\n"
