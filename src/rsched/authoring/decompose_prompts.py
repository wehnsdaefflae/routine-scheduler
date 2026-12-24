"""Every sentence the generator reads while it turns a workflow pattern plus an instruction
into a recipe (`decompose.py` asks and checks).

A recipe is LLM-written, so its rules are enforced here, at their cause: WHAT and never which
tool, instructions and never history, and a contract that names only the task. Only the last has
a fixed vocabulary, so only it is also checked by machine (`taskcontract`).
"""

from __future__ import annotations

from rsched.config.outcome import OutcomeConfig
from rsched.library.taskcontract import RECIPE_CONTRACT

from .outcome_contract import done_when_line

_CONTEXT = """\
You are generating a ROUTINE by applying a workflow pattern to a specific task.

WORKFLOW (a Python control-flow pattern — a precise depiction you do NOT execute):
---
{workflow}
---

INSTRUCTION (the task this routine runs):
---
{instruction}
---

"""

SELF_CONTAINED = """

SELF-CONTAINED — the running agent acts ONLY from main.md and the stage modules; the INSTRUCTION
above will NOT exist at run time. So INLINE every concrete detail the task needs directly into
them: exact values, thresholds, names, formats, category lists, file paths, URLs, output shapes,
completion criteria. Never write "as the instruction says" or otherwise defer to the instruction —
it is the SEED you are compiling from, not a document the run can read.

WHAT, NEVER WHICH TOOL — a recipe describes the WORK, never the toolbox. Never name a util, and
never write a util's flags or invocation. Name the CAPABILITY the step needs ("fetch the page",
"run the repo's test suite", "send the mail", "publish the site") and leave the choice of tool to
the run: it is shown the live tool catalog in its CAPABILITIES section, and it records what worked
in its own memory across runs. A tool named here is stale the day it is renamed or removed, and it
stops the run from discovering a better one. This does NOT soften the inlining rule above: TASK
facts (values, thresholds, paths, formats) belong in the recipe; TOOL choices never do.

INSTRUCTIONS, NEVER HISTORY — write only what the run must DO. The agent reading this recipe has
never seen an earlier draft of it, so a sentence contrasting the current design with a previous
one is invisible to it: it costs tokens every turn and teaches nothing, and "X was retired" or
"the old approach did Y" read as facts about the world it should act on. Forbidden in every line
you write: "no longer", "used to", "previously", "as of the last change", "was retired/replaced/
renamed", "nothing replaced it", "never reintroduce", "don't revert to", "the old/former/previous
<thing>", and dates or counts that were true once. State the current design in the present tense
and stop. Where a rule exists for a reason that matters, express the reason as a consequence of
following it now ("commit before the multi-file edit so you have an undo point"), never as the
history of the decision.

A CONTRACT NAMES ONLY THE TASK — """ + RECIPE_CONTRACT

OUTLINE_TAIL = """\
Plan this routine's STAGE OUTLINE — the set of stage modules a fresh agent will work through in
order, one per step/state of the workflow, tailored to THIS task. Each stage will be generated
as its own module from this outline.

Return JSON {"stages": [{"name", "scope", "inputs", "outputs"}, ...]} with 3-8 entries:
- name: kebab-case, concrete and specific to THIS task — the filenames are the live progress
  diagram the user watches, so each must read as this task's real step (never a generic
  workflow or function name).
- scope: what this stage ALONE covers. Scopes must be MUTUALLY EXCLUSIVE and together cover the
  workflow's whole control flow — no step of the pattern may be missing, none owned twice.
- inputs: what the stage reads (state/ files, prior stages' outputs, external sources).
- outputs: the exact files/decisions it produces (state/ paths, deliverables).
Every stage does TASK work. No stage whose scope is recording the run (a ledger entry, a work
log, a phase or notes write) or orienting on that record — the engine keeps the run's record
and hands the next run its digest, so such a stage is turns spent on nothing the task needs."""

MAIN_RULES = """\
Write "main": the routine's ENTRY (main.md body). A state machine — it tells the run to read +
follow the current stage's module with read_file, working through the stages in order (the
engine derives the run's live position from those reads: reading `stages/<name>.md` marks the
run as IN that stage — no progress bookkeeping is needed). Durable state a FUTURE run needs (a
lifecycle marker, a cursor) lives in its own `state/` file the stages define. It keeps a
`## Run flow` section and a `## Done when` section. `## Run flow` is a NUMBERED list;
every item LEADS with a **bold** stage name matching the stage filename and names its file as
`stages/<name>.md` — reference EVERY stage of the outline, in its order. Turn the pattern's
control flow into concrete prose for THIS task — never leave Python in the output.

`## Done when` lists what ONE finished run leaves behind — one line per outcome, exactly
`- d1 · <stage-name> — <outcome>`, where `<stage-name>` is the outline stage that produces it,
or `- d1 — <outcome>` when the outcome spans the whole run; ids d1, d2, … in order. Take the
pattern's DONE_WHEN as the skeleton and THIS task's words as the content. Each line is an
OUTCOME of the TASK that the run's own transcript can show — never of the run's own record (see
A CONTRACT NAMES ONLY THE TASK below); never "at least N"; never a cap
phrased as a quota ("at most one open question and only a real one", not "one open
question"); never a prohibition — what a run must never do belongs to its permissions and
rules, not here; and every line can honestly be answered "not due, because <how that was
established>" on a run where it does not apply. At its finish the run accounts for every
line; a `met` is checked against its transcript — so write what can be checked.
Whether the ROUTINE ever finishes for good is not the recipe's business: that is the
operator's finish line, kept outside the recipe. A `## Never` section is written only when the
user named prohibitions (they are listed below when they did): one line each, in their words.

PACE. Say how much one run attempts, and let it be as much as it can finish well: the turn
budget is a runaway BACKSTOP, never a ration, and a run that leaves work it could have finished
has paced itself against a counter instead of the job. Never write a per-run ARITY — "exactly
one increment", "one high-value thing", "a few", "at most N", "do not try to finish it all" —
UNLESS the work is genuinely serialized by something outside the run, and then name that thing
(one submission per round, one training job on a shared GPU, one reply per partner per week).
An external constraint stated is a boundary; an arity asserted is a brake. Equally: say what
makes a run EXIT EARLY — when nothing is due, the run establishes that, says so, and finishes.

Return ONLY the JSON object {"main": ...}."""

STAGE_RULES = """\
- Cover exactly this stage's scope — the concrete procedure (what to read, decide, do, write
  and verify), the exact `state/` files and output shapes it touches, its edge cases, and what
  done looks like; typically 20-60 lines. A one-line summary or placeholder stub is a FAILURE —
  at run time the agent has NOTHING else to act from.
- Do NOT restate other stages' procedures — each scope is owned by its own module; end by
  routing the way main.md does (the next stage, or the run's close).
- Turn the pattern's step into concrete prose for THIS task — never leave Python in the output.

Return ONLY the JSON object {"body": ...}."""


def context(workflow: str, instruction: str) -> str:
    """What every call opens with: the pattern and the task it is applied to."""
    return _CONTEXT.format(workflow=workflow, instruction=instruction)


def outline_prompt(ctx: str, pins: list[str]) -> str:
    """The first call: which stages this task has."""
    return ctx + OUTLINE_TAIL + _pin_note(pins)


def main_prompt(ctx: str, outline: list[dict], pins: list[str], *, done_when: list[str],
                never: list[str], outcome: OutcomeConfig | None) -> str:
    """The second call: main.md over the planned stages, carrying what the person settled."""
    return (ctx + "The routine's stages are already planned — the OUTLINE (each stage is "
            "generated as its own module):\n" + _outline_lines(outline) + "\n\n" + MAIN_RULES
            + _users_done(done_when) + _users_never(never) + outcome_note(outcome)
            + SELF_CONTAINED + _pin_note(pins))


def stage_prompt(ctx: str, outline: list[dict], main: str, stage: dict,
                 pins: list[str]) -> str:
    """One call per stage: its whole module, with main.md and the outline in view."""
    return (ctx + "The routine's main.md (already generated):\n---\n" + main
            + "\n---\n\nThe full stage OUTLINE (each stage is its own module):\n"
            + _outline_lines(outline) + "\n\nWrite the COMPLETE module for the stage "
            f"`{stage['name']}` (file `stages/{stage['name']}.md`) and ONLY that stage.\n"
            f"- Its scope: {stage['scope']}\n- Its inputs: {stage['inputs']}\n"
            f"- Its outputs: {stage['outputs']}\n" + STAGE_RULES
            + SELF_CONTAINED + _pin_note(pins))


def _outline_lines(outline: list[dict]) -> str:
    return "\n".join(f"- `stages/{s['name']}.md` — scope: {s['scope']} · inputs: {s['inputs']}"
                     f" · outputs: {s['outputs']}" for s in outline)


def _pin_note(pins: list[str]) -> str:
    if not pins:
        return ""
    return ("\n\nPINNED DELIVERABLES — the generated main/stages MUST keep these literal paths, "
            "serving the same role they have in the workflow pattern:\n"
            + "\n".join(f"- {p}" for p in pins))


def _users_done(done_when: list[str]) -> str:
    if not done_when:
        return ""
    return ("\n\nWhat the USER said a finished run delivers — carry each into `## Done when` in "
            "their words, merged with the pattern's skeleton:\n"
            + "\n".join(f"- {line}" for line in done_when))


def _users_never(never: list[str]) -> str:
    if not never:
        return ""
    return ("\n\nWhat the USER said a run must NEVER do — end main with a `## Never` section "
            "after `## Done when`, one `- <prohibition>` line per item, in their words:\n"
            + "\n".join(f"- {line}" for line in never))


def outcome_note(outcome: OutcomeConfig | None) -> str:
    """What the routine exists to produce, and the Done-when line naming its measures."""
    if outcome is None:
        return ""
    rows = "\n".join(f"- `{m.id}` ({m.kind}, {m.better} is better) — {m.label}"
                     for m in outcome.measures)
    return (f"\n\nWhat this routine exists to PRODUCE for {outcome.principal} — its outcome, "
            "counted after every run by its own `scripts/outcome.py`:\n" + rows + "\nAdd this "
            f"line to `## Done when`, with its d-number: `- dN — {done_when_line(outcome)}`. "
            "Make the stages keep, in `state/`, the dated records each measure is counted "
            "from. The routine is CREATED with a `scripts/outcome.py` STUB derived from these "
            "lines (D286), which counts every measure out of `state/outcome.json` and carries "
            "a TODO per measure: say in main that a run replaces that placeholder reading with "
            "real counting from those dated records — standard library only, reading only this "
            "routine's own records, printing ONE JSON object of those ids and their numbers on "
            "its last line, with a `--selftest`. Once it counts for real, a measure the records "
            "cannot support is left out, never estimated.")
