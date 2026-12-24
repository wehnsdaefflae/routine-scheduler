"""A CONTRACT names only the task: the checks, and the prompt text that states the rule.

A routine's contract is what its documents hold it to — a pattern's `DONE_WHEN`, a recipe's
`## Done when` and the steps both describe. The engine keeps the run's own record (its ledger,
stage and notes), and a finish accounts for every line, so a line asking for that record buys
bookkeeping that delivers nothing. The prompts that write these documents state the rule; the
detectors here catch only what a fixed vocabulary can be SURE of, and every match is an error.
"""

from __future__ import annotations

import ast
import re

#: What the run's OWN record is called, as `(label for the finding, pattern)`. Case matters for
#: `LEDGER`/`WORKLOG`, the file names: a lower-case "the ledger" is as often a product a routine
#: keeps for its task. A `state/` file is not here, because no word list can tell a watchlist or
#: a cursor the task needs from bookkeeping.
PROCESS_OBJECTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a LEDGER entry", re.compile(r"\bLEDGER\b|(?i:\bledger[- ]entr(?:y|ies)\b)")),
    # a rotation OF THE LEDGER: a task may rotate things of its own
    ("a ledger rotation", re.compile(r"(?i)\bledger\b(?:\.md)?\W+(?:\w+\W+){0,4}?rotat\w*"
                                     r"|\brotat(?:e|ed|es|ing|ion)\b\W+(?:\w+\W+){0,4}?ledger\b")),
    ("a work-log entry", re.compile(r"\bWORKLOG\b|(?i:\bwork[- ]?log entr(?:y|ies)\b)")),
    ("a phase write", re.compile(r"(?i)\bphase\.json\b")),
    ("a memory or notes write", re.compile(
        r"(?i)\.memory/|\bmemory (?:note|notes|entry|entries|index)\b|\bnotes\.md\b")),
    ("the finish summary's contents", re.compile(
        r"(?i)\b(?:finish|finishing|closing|final|run.s)\s+(?:summary|report)\b"
        r"|\bthe summary\b|\bsummary's\b|\*\*(?:process|work):?\*\*"
        r"|abschlusszusammenfassung")),
    ("a cursor advance", re.compile(r"(?i)\bcursor\b|\bhigh-water mark\b|\bwatermark\b")),
    ("the run's own record", re.compile(
        r"(?i)\brecords? the run\b|\b(?:the|this) run.s (?:record|row|entry)\b")),
)

#: The routine's outcome contract (`authoring/outcome_words.done_when_line`): always a task.
_OUTCOME = re.compile(r"scripts/outcome\.py")
#: Where one deliverable may end and the next begin. Recipes are written in English and German,
#: and both are held to the same rule.
_CLAUSE = re.compile(r";|,?\s+(?:and|or|und|oder|but|then)\s+|,\s+|\s+—\s+|:\s+")
_PAREN = re.compile(r"\([^()]*\)")
#: A segment is a deliverable of its OWN only when it opens like a subject and carries a finite
#: verb ("every audit pass ran over every repo"). Anything else continues its neighbour: "the
#: finish report names every pass, what shipped, and every failure" is one deliverable.
_SUBJECT = re.compile(
    r"(?i)^(?:the|a|an|every|each|all|any|no|its|this|that|his|her|their|one|exactly|both"
    r"|der|die|das|jede[rsn]?|ein(?:e|en)?|`|state/|[\w.-]+\.(?:md|json|jsonl|ya?ml))\b")
_FINITE = re.compile(
    r"(?i)\b(?:is|are|was|were|has|have|had|got|gets|ran|runs|exists?|holds?|stands?|lands?"
    r"|landed|went|goes|carries|names|leads|says|reads|matches|reflects?|passe[sd]|reached"
    r"|ist|sind|liegt|liegen|steht|stehen|hat|haben|wurde|wurden)\b")
#: A segment this short is a dangling verb or qualifier of its neighbour ("and stated").
_MIN_CLAUSE_WORDS = 3


def _segments(outcome: str) -> list[str]:
    """The outcome cut wherever a deliverable MAY end, parentheses left out."""
    out: list[str] = []
    for part in _CLAUSE.split(_PAREN.sub(" ", outcome)):
        part = part.strip(" .,`*")
        if not part:
            continue
        if out and len(part.split()) < _MIN_CLAUSE_WORDS:
            out[-1] = f"{out[-1]} {part}"
        else:
            out.append(part)
    return out


def _object(text: str) -> str | None:
    """The run's-record object a piece of text names, or None (the outcome line is a task)."""
    if _OUTCOME.search(text):
        return None
    return next((label for label, rx in PROCESS_OBJECTS if rx.search(text)), None)


def clauses(outcome: str) -> list[tuple[str, str | None]]:
    """`(clause, record it names or None)` per deliverable of one Done-when outcome."""
    out: list[tuple[str, str | None]] = []
    for seg in _segments(outcome):
        label = _object(seg)
        own = not out or label is not None or (_SUBJECT.search(seg) and _FINITE.search(seg))
        if own:
            out.append((seg, label))
        else:
            prev, prev_label = out[-1]
            out[-1] = (f"{prev}, {seg}", prev_label)
    return out


def process_only(outcome: str) -> str | None:
    """The record an outcome names when EVERY clause of it is the run's own record, else None. A
    product line may mention a record in passing and still names a task outcome.
    """
    found = clauses(outcome)
    if not found or any(label is None for _, label in found):
        return None
    return found[0][1]


def names_a_record(outcome: str) -> str | None:
    """The first run's-record object ANY clause of the outcome names, else None."""
    return next((label for _, label in clauses(outcome) if label), None)


_LEDGER = PROCESS_OBJECTS[0][1]
_NOT_THE_RUN_LEDGER = re.compile(r"(?i)\bledger(?:\.py|\s+(?:tool|script|register|file of))\b")
_WRITE = re.compile(
    r"(?i)\b(?:append\w*|writ(?:e|es|ten|ing)|wrote|add(?:s|ed|ing)?|record(?:s|ed|ing)?"
    r"|log(?:s|ged|ging)?|rotat\w*|archiv(?:e|es|ed|ing)|trim\w*|prun\w*|updat\w*)\b"
    r"|\b(?:one|exactly one|a single|this run's|the run's)\s+(?:\w+\s+)?"
    r"(?:ledger(?:\.md)?\s+)?entr(?:y|ies)\b")
_NEGATED = re.compile(r"(?i)\b(?:never|not|no|do not|don't|must not)\b[^.]{0,60}?\bledger"
                      r"|\bneither\b[^.]{0,60}?\bnor\b")
#: A sentence saying the ENGINE writes the ledger describes the mechanism and instructs no run,
#: whichever of the two it names first.
_ENGINE_AUTHOR = re.compile(r"(?i)\bengine-written\b|\bengine\b.{0,160}?\bledger"
                            r"|\bledger(?:\.md)?\W{0,3}\s+is\s+the\s+engine'?s?\b")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z*`\"(])")
_ITEM = re.compile(r"^(?:[-*+]|\d+[.)]|#+)\s")


def _sentences(text: str) -> list[tuple[int, str]]:
    """`(first line, sentence)` — a paragraph's wrapped lines are joined so a wrap cannot hide
    a sentence, and every list item or heading starts a sentence of its own.
    """
    out: list[tuple[int, str]] = []
    start = 0
    buf: list[str] = []
    for n, raw in enumerate([*(text or "").splitlines(), ""], start=1):
        line = raw.strip()
        if buf and (not line or _ITEM.match(line)):
            out.extend((start, s) for s in _SENTENCE.split(" ".join(buf)))
            buf = []
        if line:
            start = start if buf else n
            buf.append(line)
    return out


def ledger_instructions(text: str) -> list[tuple[int, str]]:
    """`(line, sentence)` per sentence telling a run to write to or rotate the ledger: a ledger
    token beside a write verb, neither negated, nor said of the ENGINE, nor about a product tool
    that shares the word.
    """
    return [(n, s) for n, s in _sentences(text)
            if _LEDGER.search(_NOT_THE_RUN_LEDGER.sub(" ", s)) and _WRITE.search(s)
            and not _NEGATED.search(s) and not _ENGINE_AUTHOR.search(s)]


def done_when_findings(lines: list[tuple[str, str]]) -> list[str]:
    """`[(id, outcome)]` → one sentence per process-only line, naming it and its record."""
    return [f"Done when {lid}: names only {label}, not a task outcome — the engine keeps the "
            f"run's record; say what the WORK produced or established ({text[:70]!r})"
            for lid, text in lines if (label := process_only(text))]


def ledger_findings(text: str) -> list[str]:
    """One sentence per ledger-write instruction in `text`."""
    return [f"line {n}: tells the run to write or rotate the ledger, which the engine writes "
            f"from the finish summary — drop the instruction ({s[:70]!r})"
            for n, s in ledger_instructions(text)]


#: A pattern's DONE_WHEN line. The step is a Python function's name, where a recipe's line
#: (`donewhen.py`) names a stage file.
_DONE_LINE = re.compile(r"^d(\d+) · [a-z_][a-z0-9_]* — (\S.*)$")
#: The dummy module a pattern imports its state helpers from (`routine.state`).
_STATE_MODULE = "routine.state"


def pattern_problems(source: str, meta: dict, filename: str) -> list[str]:
    """A library pattern's contract: DONE_WHEN in shape, every line a TASK outcome, and no ledger
    helper or ledger-write instruction anywhere in the file.

    Stricter than a recipe: every recipe decomposed from a pattern starts from it, so a line
    naming the run's record in ANY clause is an error. A harness (tagged `meta`) serves a person
    in the loop and owes no DONE_WHEN; it still owes no bookkeeping.
    """
    out = [f"{filename}: imports `ledger` from {_STATE_MODULE} — the engine writes the run's "
           "ledger from its finish summary; drop the import and every call to it"
           for name in _state_imports(source) if name == "ledger"]
    out += [f"{filename}: {f}" for f in ledger_findings(source)]
    if "meta" in (meta.get("tags") or []):
        return out
    lines = [str(x) for x in meta.get("done_when") or []]
    if not lines:
        return [*out, f"{filename}: missing DONE_WHEN (what one finished run leaves behind)"]
    parsed = [(line, _DONE_LINE.match(line)) for line in lines]
    out += [f'{filename}: DONE_WHEN line {line[:50]!r} is not "d<n> · <step> — <outcome>"'
            for line, m in parsed if not m]
    ids = [int(m[1]) for _, m in parsed if m]
    if ids != list(range(1, len(ids) + 1)):
        out.append(f"{filename}: DONE_WHEN ids run d1, d2, … in order")
    out += [f"{filename}: DONE_WHEN d{m[1]} names {label}, not a task outcome — the engine "
            f"keeps the run's record; say what the WORK produced or established"
            for _, m in parsed if m and (label := names_a_record(m[2]))]
    return out


def _state_imports(source: str) -> list[str]:
    """The state helpers a pattern imports; none for source that does not parse."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    return [alias.name for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module == _STATE_MODULE
            for alias in node.names]


_CORE = """\
The run's PROCESS RECORD is the ENGINE's, never the run's: the engine files each run's account \
from its finish summary into LEDGER.md (sealed — no run writes or rotates it), marks the run's \
stage when it reads a stage module, and files the `note` side field to the run's notes at no \
turn cost. So:"""

#: Spliced into `generate.FORMAT_SPEC` — the pattern author's form of the rule.
PATTERN_CONTRACT = _CORE + """
- No step whose job is recording the run: no record/log/bookkeeping step, no ledger write, no \
ledger rotation, no phase write between steps, no orient step that reads the whole ledger (the \
state digest already carries what the last run left).
- A state/ file holds the PRODUCT, or a cross-run cursor the TASK needs (what was already seen, \
the lifecycle phase). A state update a run repeats the same way every run is a `script` call, \
never a field-by-field edit.
- Import `phase` only when PHASES has more than one entry, and set it only at a cross-run \
lifecycle milestone.
- Every DONE_WHEN line names a TASK outcome — what the work produced or established. Never a \
ledger entry, a state/phase/memory/notes write, a cursor advance as such, or what the finish \
summary must contain."""

#: Spliced into the materialization prompts — the recipe author's form of the rule.
RECIPE_CONTRACT = _CORE + """
- No stage, and no step of one, whose job is recording the run: never tell a run to append to \
or rotate LEDGER.md, keep a work log, or write state/phase.json to mark which stage it is in. \
No orient step that reads the whole ledger — the state digest carries what the last run left.
- A run writes state/ only for the PRODUCT, or for a cross-run cursor the TASK needs (what was \
already seen, a lifecycle phase that changes across runs). A state update the run repeats the \
same way every run is a call to one of the routine's own scripts, never a field-by-field edit.
- Every `## Done when` line names a TASK outcome — what the work produced or established. Never \
a ledger entry, a state/phase/memory/notes write, a cursor advance as such, or what the finish \
summary must contain: the run accounts for every line at its finish, so a line about its own \
record buys bookkeeping and delivers nothing."""
