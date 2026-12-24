"""Draft a new workflow pattern with the system model: one draft, held to the library lint with
one repair round, then committed and in circulation at once.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.ids import slugify
from rsched.core.paths import atomic_write
from rsched.endpoints import EndpointRegistry
from rsched.endpoints.subcall import subcall
from rsched.git import libgit
from rsched.library import docs
from rsched.library.pyworkflow import parse_py
from rsched.library.repo import rules_dir, workflows_dir
from rsched.library.taskcontract import PATTERN_CONTRACT
from rsched.library.workflows import read_workflow
from rsched.lint.workflows import lint_workflow_py

DRAFT_TIMEOUT_S = 180

#: The library pattern the drafter is shown to imitate.
EXAMPLE_PATTERN = "general-task"

FORMAT_SPEC = '''A library workflow is a single self-contained Python file (.py) that DEPICTS a
routine's control flow — it is NEVER executed. Structure:

"""<module docstring: what the workflow does, and that it is a PATTERN acted out in \
engine actions>"""

# Dummy parameter imports — each NAMES one piece of information the clarifier fixes for the concrete
# task; the trailing comment gives its type and meaning. They never resolve at run time.
from routine.params import (
    PARAM_ONE,    # <type> — <what it means>
    PARAM_TWO,    # <type> — <what it means>
)
from routine.actions import read_file, write_file, util, write_util, child, wait, \
ask_user, finish
from routine.state import phase    # ONLY when PHASES has more than one entry — the cross-run \
lifecycle phase (state/phase.json)

META = {
    "name": "<Human name>", "slug": "<kebab-case, equals the filename>",
    "description": "<one line: what this workflow does>",
    "when_to_use": "<2-4 sentences a matcher uses to pair instructions with this workflow>",
    "version": 1,
    "tags": [<at least 3 tags>],
    "includes": [<rule slugs from the available list — the general rules this pattern \
suggests>],
    "tools": None,      # or a list of allowed action kinds, e.g. ["read_file", "write_file", \
"finish"]
}
PHASES = [<cross-run phases>]       # or ["steady"] when there are no cross-run milestones
DONE_WHEN = ["d1 · <step> — <outcome>", ...]   # what one finished run leaves behind

def main():
    """The per-run control flow. Use real Python — if/elif/else, for/while, try/except, match — and
    call the engine actions. Keep it a PATTERN (generic to the shape of task), not one task's
    specifics."""
    ...

# Define one function per step; each function's docstring is that step's detail.

if __name__ == "__main__":
    main()

META / PHASES / DONE_WHEN must be plain literals (they are parsed statically with ast, never
run).
Write a DONE_WHEN list literal: what ONE finished run of this kind leaves behind, one string per
outcome, `"d1 · <step> — <outcome>"` where <step> is the step function that produces it. Each is a
TASK outcome a run's own transcript can show (see A CONTRACT NAMES ONLY THE TASK); never "at least
N"; never a cap phrased as a quota; never a prohibition (what a run must never do belongs to
permissions and rules); and each must be answerable "not due, because …" on a run where it does not
apply. Whether a routine ever finishes for good is NOT the pattern's to say — that is the
operator's finish line.
Use the full range of Python control flow wherever it makes the process clearer.

STEP SIZE — how much one run attempts. `main()` must SAY this, and the answer is: as much as
the run can finish well. The turn budget is a runaway BACKSTOP, never a ration; a run that
leaves work it could have finished has paced itself against a counter instead of against the
job. So do NOT write a per-run ARITY — "exactly ONE increment", "one high-value thing", "a
few", "at most N", "so no run tries everything", "never try to finish it all in one fire" —
UNLESS the work is genuinely serialized by something outside the run, and then NAME that thing
in the same breath (one submission per round; one training job on a shared GPU; one reply per
partner per week). An external constraint stated is a boundary a run can reason about; an
arity asserted is a brake that binds long after the reason for it is gone. Prefer a loop that
keeps taking work while work remains and the budget can still finish AND verify the next item
cleanly, stopping at a clean boundary rather than half-building.

EXIT EARLY. `main()` must also say what makes a run finish with little or nothing done: when
nothing is due, the run establishes that, says so plainly, and finishes. A pattern that only
describes the busy path teaches a run to manufacture work.

A TERMINAL PHASE. The LAST entry of PHASES must be one `main()` actually BRANCHES into — the
end of the job, where the run verifies the deliverable a final time, tells the user where it
lives, and stops. A phase named in PHASES that nothing consumes is a lie the reader believes:
`wind-down` and `wrap-up` sat in two library patterns and five live recipes for months while
appearing NOWHERE in the engine. If the workflow is genuinely open-ended, give it a single
phase and say so in the docstring — do not name an ending you do not implement.

A CONTRACT NAMES ONLY THE TASK. ''' + PATTERN_CONTRACT


def draft_workflow(server: ServerConfig, instruction: str, hint: str = "",
                   on_usage: Callable[[dict], None] | None = None) -> str:
    """Draft, lint, write and commit a pattern fitted to `instruction`; returns its slug.

    Raises RuntimeError when the model says nothing or its draft fails the lint twice, and then
    nothing is written. `on_usage` gets each completion's usage, so a run drafting a pattern
    books the spend on its own budget.
    """
    home = server.libraries_home
    rules = sorted(docs.slugs(rules_dir(home)))
    endpoint, ref = EndpointRegistry(server).for_system()

    def ask(prompt: str, purpose: str) -> str:
        reply = subcall(endpoint, ref, [{"role": "user", "content": prompt}], purpose=purpose,
                        kind="generate", timeout=DRAFT_TIMEOUT_S, allow_empty=True)
        if on_usage is not None and reply.usage:
            on_usage(reply.usage)       # a silent reply was paid for too
        if reply.is_empty():
            raise RuntimeError(
                f"{ref.endpoint}/{ref.model} returned an EMPTY completion for {purpose!r} "
                f"(stop_reason={reply.stop_reason or 'unreported'}) — nothing was drafted")
        return _strip_fence(reply.text)

    def lint(source: str) -> tuple[str, list[str]]:
        slug = _slug_of(source) or slugify(instruction[:40])
        return slug, lint_workflow_py(source, filename=f"{slug}.py", rule_slugs=rules)

    source = ask(_draft_prompt(home, instruction, hint, rules), "Draft workflow")
    slug, problems = lint(source)
    if problems:
        source = ask(f"This Python workflow file failed lint:\n{source}\n\nProblems:\n"
                     + "\n".join(f"- {p}" for p in problems)
                     + "\n\nReply with ONLY the corrected complete .py file content.",
                     "Fix drafted workflow")
        slug, problems = lint(source)
    if problems:
        raise RuntimeError(f"generated workflow failed lint twice: {problems}")
    return _add_to_library(server, slug, source)


def _draft_prompt(home: Path, instruction: str, hint: str, rules: list[str]) -> str:
    _, example = read_workflow(home, EXAMPLE_PATTERN)
    return (
        "Draft ONE new workflow file for the workflow library, for recurring instructions "
        f"shaped like this one:\n\nINSTRUCTION:\n{instruction}\n\n"
        + (f"SHAPE HINT: {hint}\n\n" if hint else "")
        + f"{FORMAT_SPEC}\n\nAvailable rules for `includes`: {rules}\n\n"
        f"A good existing workflow for reference:\n\n{example}\n\n"
        "Requirements: generalize (the workflow is a PATTERN — the instruction stays separate), "
        "depict the control flow with real Python, version: 1. "
        "NEVER name a util or show its flags — name the CAPABILITY a step needs ('fetch the "
        "page', 'publish the site') and leave the tool to the run, which is shown the live util "
        "catalog at run time. A named tool goes stale and pre-empts that discovery. "
        "Write INSTRUCTIONS, NEVER HISTORY: the agent that reads this pattern has never seen an "
        "earlier draft of it, so state the current design in the present tense and stop. No "
        "'no longer', 'used to', 'previously', 'was retired/replaced', 'never reintroduce', "
        "'the old <thing>', and no dates or counts that were true once. "
        "Reply with ONLY the complete .py file content."
    )


def _add_to_library(server: ServerConfig, slug: str, source: str) -> str:
    """Write and commit the pattern under the first free slug (`x`, `x-2`, `x-3`, …), so it
    never overwrites one. Returns that slug, which its META names too.
    """
    home = server.libraries_home
    free, n = slug, 2
    while (path := workflows_dir(home) / f"{free}.py").exists():
        free = f"{slug}-{n}"
        n += 1
    if free != slug:
        source = re.sub(r"([\'\"]slug[\'\"]\s*:\s*[\'\"])" + re.escape(slug) + r"([\'\"])",
                        r"\g<1>" + free + r"\g<2>", source, count=1)
    # atomic: the catalog, the lint and the library sync read this directory live
    atomic_write(path, source.rstrip() + "\n")
    libgit.commit(home, f"draft workflow {free} (generated on demand)",
                  routines_home=server.routines_home, paths=[f"workflows/{free}.py"])
    return free


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        for lang in ("python", "py"):
            if text.lstrip().startswith(lang):
                text = text.lstrip()[len(lang):]
                break
    return text.strip()


def _slug_of(draft: str) -> str:
    try:
        return str(parse_py(draft).get("slug", ""))
    except (SyntaxError, ValueError):
        return ""
