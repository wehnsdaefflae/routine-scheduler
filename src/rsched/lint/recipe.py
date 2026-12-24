"""A routine's own recipe — `main.md` and `stages/*.md` — against its files and config.

A recipe is revised in place, one anchor at a time, and no write path reads the finished
document back. Only what a machine can be sure of is asked, from the routine dir alone.

Two severities: `recipe_notes` reports (a recipe is a hand-tuned document, and a check that
failed the command over a phrasing would be switched off), while `recipe_errors` and
`tool_name_breaches` fail `rsched validate`.
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path

import frontmatter
import yaml

from rsched.library import donewhen, taskcontract
from rsched.library.stages import STAGES_DIR
from rsched.permissions.capabilities import GATED_KINDS
from rsched.scheduling.gates import admit_script

from .toolnames import tool_names

#: Below this many characters a paragraph is a heading, a list stub or a one-line rule —
#: too short for near-identity to mean anything but coincidence.
MIN_BLOCK = 100
#: How alike two blocks of one file must be to read as an edit that left the old one standing.
RESTATED_RATIO = 0.85

#: routine slug -> how many tool-name findings its recipe may still carry. A ratchet: an entry
#: only shrinks, and adding one is a decision about that routine's prose, never a way past a red.
TOOL_NAME_BASELINE: dict[str, int] = {}

_STAGE_REF = re.compile(r"stages/([A-Za-z0-9._-]+)\.md")
#: A `scripts/<name>.py` a step would CALL. A parent directory in front of it means another
#: routine's script (`~/routines/*/scripts/x.py`), which the `script` action cannot resolve.
_SCRIPT_REF = re.compile(r"(?<![\w*./~-])scripts/([A-Za-z0-9_-]+)\.py")
#: The admission predicate, whose name the daemon owns in every routine: a recipe naming it
#: describes the platform's contract, not a script of its own.
_DAEMON_OWNED_SCRIPTS = frozenset({admit_script.ADMIT})
#: An action kind the way recipes name kinds, in backticks; a bare word is prose.
_KIND_REF = re.compile(r"`([a-z_]+)`")


def recipe_files(routine_dir: Path) -> tuple[dict[str, str], list[str]]:
    """`({"main.md": body, "stages/<x>.md": body, …}, notes)`: the recipe without its
    frontmatter, which is provenance and not instruction, and a note per file whose frontmatter
    is not valid YAML (that file is judged as written).
    """
    out: dict[str, str] = {}
    notes: list[str] = []
    for path in [routine_dir / "main.md", *sorted((routine_dir / STAGES_DIR).glob("*.md"))]:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        rel = path.name if path.parent == routine_dir else f"{STAGES_DIR}/{path.name}"
        try:
            out[rel] = frontmatter.loads(text).content
        except yaml.YAMLError as exc:
            out[rel] = text
            notes.append(f"{rel}: its frontmatter is not valid YAML "
                         f"({getattr(exc, 'problem', None) or exc}) — fix it in place")
    return out, notes


def recipe_notes(routine_dir: Path, capabilities: dict | None = None) -> list[str]:
    """What this routine's recipe says that its own files and config do not bear out.

    One `<file>: <what is wrong> — <what settles it>` line per finding. Never raises, and
    never needs the library or the network: `rsched validate` walks every routine.
    """
    files, unparsed = recipe_files(routine_dir)
    if "main.md" not in files:
        return []
    return [*unparsed,
            *_stage_routing(files),
            *_done_when(files),
            *_mixed_records(files),
            *_missing_scripts(routine_dir, files),
            *_ungranted_kinds(files, capabilities),
            *_named_tools(files),
            *_restated_blocks(files)]


def recipe_errors(routine_dir: Path) -> list[str]:
    """The recipe's contract defects — `<file>: <finding>` per Done-when line about nothing
    but the run's own record and per sentence telling the run to write or rotate the ledger.
    Every finish accounts for such a line, so it buys bookkeeping on every run.
    """
    files, _ = recipe_files(routine_dir)
    if "main.md" not in files:
        return []
    lines = [(ln["id"], ln["text"]) for ln in donewhen.parse(files["main.md"])]
    return [*(f"main.md: {f}" for f in taskcontract.done_when_findings(lines)),
            *(f"{rel}: {f}" for rel, body in files.items()
              for f in taskcontract.ledger_findings(body))]


def _mixed_records(files: dict[str, str]) -> list[str]:
    """A Done-when line naming the run's record in SOME clause — a task line carrying
    bookkeeping it does not need (the all-record lines are `recipe_errors`').
    """
    return [f"main.md: Done when {ln['id']} also asks for {label} — keep the task outcome, "
            f"drop the record clause (the engine keeps the run's record)"
            for ln in donewhen.parse(files["main.md"])
            if not taskcontract.process_only(ln["text"])
            and (label := taskcontract.names_a_record(ln["text"]))]


def _done_when(files: dict[str, str]) -> list[str]:
    """`main.md`'s `## Done when` in the one shape every finish is held to: a malformed line is
    a line no finish can account for; a stage it names must be a module of this recipe.
    """
    return [f"main.md: {p} — fix the line in place"
            for p in donewhen.problems(files["main.md"], set(_stage_names(files)))]


def _stage_names(files: dict[str, str]) -> list[str]:
    return [rel.removeprefix(f"{STAGES_DIR}/").removesuffix(".md")
            for rel in files if rel != "main.md"]


def _stage_routing(files: dict[str, str]) -> list[str]:
    """Both directions of the stage map: a module nothing routes to, a route to no module.

    A stage is routed to when any OTHER recipe file names it: usually `main.md`'s run-flow
    list, but a sibling stage handing over directly counts the same.
    """
    stems = _stage_names(files)
    notes: list[str] = []
    for rel, body in files.items():
        notes.extend(f"{rel}: routes to `{STAGES_DIR}/{ref}.md`, which does not exist — "
                     f"write the module or drop the step"
                     for ref in sorted(set(_STAGE_REF.findall(body))) if ref not in stems)
    for stem in stems:
        elsewhere = "\n".join(body for rel, body in files.items()
                              if rel != f"{STAGES_DIR}/{stem}.md")
        # word-ish boundaries keep a short stem from matching inside a longer one
        if not re.search(rf"(?<![a-z0-9-]){re.escape(stem.lower())}(?![a-z0-9-])",
                         elsewhere.lower()):
            notes.append(f"{STAGES_DIR}/{stem}.md: no other recipe file names this stage — "
                         f"nothing routes to it, so no run will read it")
    return notes


def _missing_scripts(routine_dir: Path, files: dict[str, str]) -> list[str]:
    """A step calling `scripts/<name>.py` the routine does not have.

    Only asked of a routine that HAS a `scripts/` dir: in any other, a `scripts/…` path
    belongs to some project it works inside.
    """
    if not (routine_dir / "scripts").is_dir():
        return []
    notes: list[str] = []
    for rel, body in files.items():
        notes.extend(f"{rel}: names `scripts/{name}.py`, which this routine does not have — "
                     f"write it, or drop the step that calls it"
                     for name in sorted(set(_SCRIPT_REF.findall(body)))
                     if name not in _DAEMON_OWNED_SCRIPTS
                     and not (routine_dir / "scripts" / f"{name}.py").is_file())
    return notes


def _ungranted_kinds(files: dict[str, str], capabilities: dict | None) -> list[str]:
    """A step naming a gated action kind the routine's capabilities do not enable.

    The person edits `routine.yaml` and the routine edits its recipe, so a capability switched
    off leaves the step that used it standing.
    """
    held = set((capabilities or {}).get("actions") or [])
    notes: list[str] = []
    for rel, body in files.items():
        notes.extend(f"{rel}: names the `{kind}` action, which this routine's capabilities do "
                     f"not enable — enable it, or drop the step"
                     for kind in sorted({k for k in _KIND_REF.findall(body)
                                         if k in GATED_KINDS and k not in held}))
    return notes


def _named_tools(files: dict[str, str]) -> list[str]:
    """Every step that calls a tool by name instead of naming the capability it needs."""
    return [note for rel, body in files.items()
            for note in tool_names(body, filename=rel, subject="a recipe")]


def tool_name_breaches(slug: str, routine_dir: Path) -> list[str]:
    """Every way this recipe is over its `TOOL_NAME_BASELINE`: more findings than it allows, or
    an entry allowing more than the recipe still needs, which could otherwise be spent again.
    """
    allowed = TOOL_NAME_BASELINE.get(slug, 0)
    notes = _named_tools(recipe_files(routine_dir)[0])
    if len(notes) < allowed:
        return [(f"main.md: the tool-name baseline still allows {slug} {allowed} findings and "
                 f"its recipe now has {len(notes)} — lower the entry in "
                 f"`lint/recipe.TOOL_NAME_BASELINE` (delete it at zero) so the exemption "
                 f"cannot be spent again")]
    return [f"{note} [over the tool-name baseline: {len(notes)} findings, {allowed} allowed]"
            for note in notes[allowed:]]


def _blocks(body: str) -> list[tuple[int, str]]:
    """`(line number, whitespace-normalized text)` per paragraph worth comparing."""
    out: list[tuple[int, str]] = []
    start = 0
    buf: list[str] = []
    for n, line in enumerate(body.splitlines(), start=1):
        if line.strip():
            if not buf:
                start = n
            buf.append(line)
            continue
        if buf:
            out.append((start, " ".join(" ".join(buf).split())))
            buf = []
    if buf:
        out.append((start, " ".join(" ".join(buf).split())))
    return [(n, text) for n, text in out if len(text) >= MIN_BLOCK]


def _restated_blocks(files: dict[str, str]) -> list[str]:
    """Two blocks of ONE file that say nearly the same thing — an edit that inserted its
    replacement and left the original standing, which is how a document comes to contradict
    itself without any line of it being wrong.

    Within one file only: across files near-identity is the normal shape, since `main.md`
    names what each stage then says in full.
    """
    notes: list[str] = []
    for rel, body in files.items():
        blocks = _blocks(body)
        reported: set[int] = set()
        for i, (line_a, a) in enumerate(blocks):
            if i in reported:
                continue
            for j in range(i + 1, len(blocks)):
                line_b, b = blocks[j]
                if j in reported or abs(len(a) - len(b)) > max(40, 0.3 * len(a)):
                    continue
                matcher = difflib.SequenceMatcher(None, a, b)
                if matcher.quick_ratio() < RESTATED_RATIO or matcher.ratio() < RESTATED_RATIO:
                    continue
                reported.update({i, j})
                notes.append(f"{rel}: the blocks at lines {line_a} and {line_b} say nearly the "
                             f"same thing — keep one: {a[:70]!r}…")
                break
    return notes
