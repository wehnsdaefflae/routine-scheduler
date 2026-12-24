"""Recipe hygiene — the cruft and self-contradiction a hand-edited recipe accumulates (F516).

`lint.py` gates what the LIBRARY holds. This reads the other half: a routine's OWN
materialized recipe — `main.md` plus `stages/*.md` — after runs have been editing it.
A recipe is revised in place, one anchor at a time, by the routine itself (a revise leg)
and by routine-improver; nothing in the write path ever reads the finished document back.
R1710 is what that costs: a run spent eleven turns editing its own recipe, was asked twice
by the operator whether cruft remained, re-read the whole file and found three pieces.

What is checked is what a machine can be SURE of — a reference with nothing behind it, a
module nothing routes to, a step the routine's capabilities cannot perform, a block an
edit left standing beside its own replacement. Semantic contradiction past that is
routine-improver's periodic lens, which already hunts it with a model and a whole run's
budget; a regex has no business guessing at it.

Every `recipe_notes` row is a REPORT and never a verdict. A recipe is a hand-tuned document
written by the person and the run that own it: a check that failed `rsched validate` over a
phrasing would be switched off within a week, and the defects here are all cheap to read and
sometimes deliberate. So `cmd_validate` prints these and leaves the exit code alone.

`recipe_errors` is the one exception, and it is not a phrasing: a recipe that makes its run
write the ledger, or a Done-when line about nothing but the run's own record, is a CONTRACT
defect (P2, `taskcontract`) — every finish must account for that line, so it buys bookkeeping
on every run, and the operator has called a routine mostly concerned with bookkeeping a
critical failure. Those rows FAIL the command. A Done-when line that names a record in only
SOME of its clauses still names a task outcome, so it is a note (`recipe_notes`).
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path

import frontmatter
import yaml

from rsched.library import taskcontract
from rsched.library.statemap import STAGES_DIR
from rsched.permissions.capabilities import GATED_KINDS
from rsched.scheduling.gates import gate_prepare

#: Below this many characters a paragraph is a heading, a list stub or a one-line rule —
#: too short for near-identity to mean anything but coincidence.
MIN_BLOCK = 100
#: How alike two blocks of one file must be to read as an edit that left the old one standing.
#: Measured over the 35 live recipes: no pair reaches it, so today the check is a floor and
#: not a source of noise.
RESTATED_RATIO = 0.85

_STAGE_REF = re.compile(r"stages/([A-Za-z0-9._-]+)\.md")
#: A `scripts/<name>.py` a step would CALL. The path must stand on its own: a parent directory
#: in front of it means it is NOT `<this routine>/scripts/<name>.py` — the only thing the
#: `script` action resolves — so it cannot be a call this routine makes. F533 measured both
#: shapes on the live fleet: a glob over other routines (`ls -1 ~/routines/*/scripts/gate.py`,
#: routine-improver's census of who holds a run-gate predicate) and another routine's own dir.
_SCRIPT_REF = re.compile(r"(?<![\w*./~-])scripts/([A-Za-z0-9_-]+)\.py")
#: The admission predicate's script name, which the DAEMON owns in every routine
#: (`daemon/gate_prepare.ADMIT`). A recipe naming it is describing the platform's contract —
#: typically a step that INSTALLS the predicate into another routine — not calling its own
#: tooling, so "write it, or drop the step that calls it" is advice neither routine can take.
#: F533 measured it on the live fleet: routine-improver's run-gate lens ("the predicate is the
#: target's own", "check that filename is free before you write it") and config-optimizer's
#: surface lens both discuss it, and neither owns a file by that name.
_DAEMON_OWNED_SCRIPTS = frozenset({gate_prepare.ADMIT})
#: A TOOL CALL a recipe spells out: `gu <name>` (a util from a script or a shell line) or
#: `util name=<name>` (the action's own call form). Both NAME the tool, which is what the
#: operator's standing order forbids — see `_named_tools`. The form is deliberately narrow:
#: a util's name in prose ("the mail account", "a git history") is ordinary English, and a
#: linter that matched it would be switched off in a week.
_TOOL_CALL = re.compile(r"(?:\bgu\s+|\butil\s+name=\[?\"?)([a-z][a-z0-9-]{2,})\b")
#: The catalog's own meta-verbs, which are NOT tools: `util name=list` asks what exists and
#: `util name=search` finds one by need. Prose telling a run to look the catalog up is the
#: opposite of the breach — it is how a run names a capability and lets the catalog answer
#: with the tool. Measured on the live fleet: self-audit's evidence stage was the one hit.
_CATALOG_VERBS = frozenset({"list", "search"})
#: An action kind a recipe names the way recipes name kinds — in backticks. Bare words are
#: prose ("the filter script", "a shell-driven agent") and matching them is pure noise.
_KIND_REF = re.compile(r"`([a-z_]+)`")


def recipe_files(routine_dir: Path) -> tuple[dict[str, str], list[str]]:
    """`({"main.md": body, "stages/<x>.md": body, …}, notes)` — the recipe, frontmatter
    stripped, and a note per file whose frontmatter is not valid YAML (that file is judged as
    written: the engine reads `tools:` and the provenance from the block, so it is a finding).

    Frontmatter is provenance (the pattern a recipe was materialized from) and carries an
    ALPHABETICAL module list, so leaving it in would make every stage look routed-to.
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

    One `<file>: <what is wrong> — <what settles it>` line per finding, empty for a clean
    recipe (which is most of them). Never raises and never asks a question it cannot
    answer from the routine dir alone: `rsched validate` walks every routine, and a check
    that needed the library or the network would make the command an outage away from red.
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
    """
    from rsched.library.donewhen import parse

    files, _ = recipe_files(routine_dir)
    if "main.md" not in files:
        return []
    lines = [(ln["id"], ln["text"]) for ln in parse(files["main.md"])]
    return [*(f"main.md: {f}" for f in taskcontract.done_when_findings(lines)),
            *(f"{rel}: {f}" for rel, body in files.items()
              for f in taskcontract.ledger_findings(body))]


def _mixed_records(files: dict[str, str]) -> list[str]:
    """A Done-when line naming the run's record in SOME clause — a task line carrying
    bookkeeping it does not need (the all-record lines are `recipe_errors`').
    """
    from rsched.library.donewhen import parse

    return [f"main.md: Done when {ln['id']} also asks for {label} — keep the task outcome, "
            f"drop the record clause (the engine keeps the run's record)"
            for ln in parse(files["main.md"])
            if not taskcontract.process_only(ln["text"])
            and (label := taskcontract.names_a_record(ln["text"]))]


def _done_when(files: dict[str, str]) -> list[str]:
    """`main.md`'s `## Done when` in the one shape every finish is held to: a malformed line is
    a line no finish can account for; a stage it names must be a module of this recipe.
    """
    from rsched.library.donewhen import problems

    stems = {rel.removeprefix(f"{STAGES_DIR}/").removesuffix(".md")
             for rel in files if rel != "main.md"}
    return [f"main.md: {p} — fix the line in place" for p in problems(files["main.md"], stems)]


def _stage_routing(files: dict[str, str]) -> list[str]:
    """Both directions of the stage map: a module nothing routes to, a route to no module.

    A stage is ROUTED-TO when any OTHER recipe file names it — `main.md`'s run-flow list is
    the usual way, but a sibling stage handing over directly (routine-improver's lenses)
    counts the same. Word-ish boundaries keep a short stem from matching inside a longer one.
    """
    stems = [rel.removeprefix(f"{STAGES_DIR}/").removesuffix(".md")
             for rel in files if rel != "main.md"]
    notes: list[str] = []
    for rel, body in files.items():
        notes.extend(f"{rel}: routes to `{STAGES_DIR}/{ref}.md`, which does not exist — "
                     f"write the module or drop the step"
                     for ref in sorted(set(_STAGE_REF.findall(body))) if ref not in stems)
    for stem in stems:
        elsewhere = "\n".join(body for rel, body in files.items()
                              if rel != f"{STAGES_DIR}/{stem}.md")
        if not re.search(rf"(?<![a-z0-9-]){re.escape(stem.lower())}(?![a-z0-9-])",
                         elsewhere.lower()):
            notes.append(f"{STAGES_DIR}/{stem}.md: no other recipe file names this stage — "
                         f"nothing routes to it, so no run will read it")
    return notes


def _missing_scripts(routine_dir: Path, files: dict[str, str]) -> list[str]:
    """A step calling `scripts/<name>.py` the routine does not have.

    Only asked of a routine that HAS a `scripts/` dir: one without it has no script tooling
    at all, and a `scripts/…` path in its prose belongs to some project it works inside.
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

    The two halves are owned apart — the user edits `routine.yaml`, the routine and its
    improver edit the recipe — so a capability switched off leaves the step that used it
    standing, and the run reads an instruction it will be denied the moment it follows it.
    """
    held = set((capabilities or {}).get("actions") or [])
    notes: list[str] = []
    for rel, body in files.items():
        notes.extend(f"{rel}: names the `{kind}` action, which this routine's capabilities do "
                     f"not enable — enable it, or drop the step"
                     for kind in sorted({k for k in _KIND_REF.findall(body)
                                         if k in GATED_KINDS and k not in held}))
    return notes


_LIBRARY_REPO = (r"(?:~|/home/[^/\s`]+)/\.local/share/"
                 r"routine-scheduler-libraries/?(?=\s|`|$)")


def _library_subject(text: str, call: re.Match[str]) -> bool:
    """A library entry being judged, or this scheduler's library being published (R3467).

    Judge each occurrence, never the routine's name or all of its tooling prose. These are
    conservative, explicit subject forms from global-utils-review and library-sync; an
    unrelated implementation call in the same paragraph/file must still be reported.
    """
    before = text[:call.start()].rsplit("\n\n", 1)[-1]
    if (re.search(r"\b(?:review|audit|retire|rename|consolidate|fold|remove)\s+the\s+"
                  r"(?:catalog|library)\s+(?:entry|util)\s+`$", before, re.IGNORECASE)
            and re.match(r'"?\]?`', text[call.end():])):
        return True
    if (re.search(r"\b(?:right|correct)\s+verdict\s+(?:is|was)\s+`$", before, re.IGNORECASE)
            and f"`{call[1]}`" in before
            and re.search(r"\bowns\s+its\s+subject\b", before, re.IGNORECASE)):
        return True
    command = re.match(r"gu\s+(rsched\s+export|git\s+(?:sync|inspect))\b([^`\n]*)",
                       text[call.start():])
    if not command:
        return False
    args = command[2].strip()
    if re.match(_LIBRARY_REPO, args):
        return True
    if command[1] == "rsched export":
        return False
    # Bare references to an operation already targeting the library: the bulk-prune check
    # ("look with `gu git inspect`") and the push receipt ("requires `gu git sync`").
    reference = (r"\bbulk\s+prune\b[^`]*\blook with\s+`$"
                 if command[1] == "git inspect" else
                 r"\blanded\s+push\b[^`]*\brequires\s+`$")
    return (not args and re.search(reference, before, re.IGNORECASE) is not None
            and re.search(rf"\bgu\s+{re.escape(command[1])}\s+{_LIBRARY_REPO}", text)
            is not None)


def tool_names(text: str, *, filename: str, subject: str) -> list[str]:
    """Implementation calls, one finding per tool; library subjects are not implementations.

    `subject` identifies the prose's owner: the library FAILS lint for a breach; existing
    live recipes get a NOTE, so enforcing the order does not break their validation.
    """
    return [f"{filename}: names the tool `{tool}` — {subject} names the CAPABILITY it needs, "
            f"never a tool or its flags. Rewrite this step to name the capability instead; "
            f"retain service/protocol names and discover the tool from the live catalog "
            f"(the operator's standing order, 2026-11-13): tools change under the document"
            for tool in sorted({m.group(1) for m in _TOOL_CALL.finditer(text)
                                if m[1] not in _CATALOG_VERBS and not _library_subject(text, m)})]


def _named_tools(files: dict[str, str]) -> list[str]:
    """A step naming a TOOL — `gu <name>`, `util name=<name>` — instead of the capability.

    The operator's standing order (2026-11-13): *"we should have a standing order FOR MONTHS
    saying that recipes don't mention utils by name"*. The reason is lifetime: a tool is an
    implementation detail that changes under the recipe that names it, so a recipe naming one
    carries a maintenance debt nothing surfaces — a renamed flag, a folded verb or a removed
    util leaves the step standing and the run follows an instruction that no longer works.
    The cost is measurable: a contract change was priced at "31 routines and 14 patterns to
    migrate", a figure that exists only because nothing had ever enforced the order.

    This matches the CALL FORM, not a catalog of names: `recipelint` may not read the library
    (its charter — `rsched validate` walks every routine and must not need the library or the
    network), and the call form is what a machine can be sure of from the routine dir alone.
    So `gu mail` and `util name=["mail"]` are findings; the word "mail" in prose is not.
    """
    return [note for rel, body in files.items()
            for note in tool_names(body, filename=rel, subject="a recipe")]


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

    Within one file only. Across files near-identity is the normal shape: `main.md` names
    what each stage does and the stage then says it again in full, and reporting that pair
    would bury the real ones.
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
