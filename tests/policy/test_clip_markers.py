"""Every CLIP MARKER this engine writes, against the shape `engine/prompt/digesttail.clip`
defines: how much was dropped, and WHERE THE WHOLE LIVES. The idiom's hardest-won property is the
WORDING — F660 measured a bare slice making "a truncated report read exactly like a complete one",
and R2436's cut tail WAS its question, leaving that exchange unclosable — so this is the inventory
nobody had (R4490), holding the class shut rather than merging the copies: a new marker registers
here, where the shape is stated, and a marker that names no route carries its reason, because an
undocumented exception reads exactly like an oversight.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "rsched"

#: What a marker opens with. TWO of them, which is the finding itself: the bounded-history clip
#: and the observation cap open `[... `, while a delivered report's cut detail opens
#: `[TRUNCATED:`. The wordings are not merged here — they are INVENTORIED, so the next reader
#: meets the shape instead of the sixth unregistered copy.
OPENERS = ("[... ", "[TRUNCATED:")

#: Every marker, by the module that writes it → why its clip exists and what it names as the
#: route to the whole. `route: ""` is an EXCEPTION and carries its reason: the one marker that
#: elides a middle (both ends are present, so nothing is missing to go and read) and the two
#: whose block heading names the route one line above the marker.
INVENTORY: dict[str, dict] = {
    "engine/prompt/digesttail.py": {
        "what": "the bounded-history clip BOTH ways — `clip` keeps the head, `clip_newest` the "
                "tail — and the HOME of this idiom. The notes tail and the ledger tail are this "
                "marker now, not two copies of it",
        "route": "its caller's `read_with`",
    },
    "engine/memory/index.py": {
        "what": "the .memory/ catalogue in the state digest",
        "route": "memory_read name=index — the ACTION, since read_file refuses .memory/ paths",
    },
    "engine/memory/notegrep.py": {
        "what": "the matches of a note search",
        "route": "the note itself, paged from any line number the body printed",
    },
    "engine/files/readwindow.py": {
        "what": "one page of a file read",
        "route": "the same read resumed — `start_line`, plus `start_char` inside a long line",
    },
    "engine/observations/outputs.py": {
        "what": "the list of spilled util outputs",
        "route": "",
        "why_no_route": "its own block heading, one line above, says to read_file one of them",
    },
    "engine/observations/truncation.py": {
        "what": "the observation size cap",
        "route": "the spill file, resumed at `resume_at` — for the head-kept cut",
    },
    "engine/prompt/digest.py": {
        "what": "the working plan in the state digest",
        "route": "state/plan.md",
    },
    "messages/reports/delivery.py": {
        "what": "the cap on a DELIVERED report detail",
        "route": "/api/items, which any routine token may GET, and .control/reports.jsonl",
    },
}

#: File-like tokens a marker may name which exist per RUN or per INSTANCE, not in this tree: a
#: routine's own state files, the shared report ledger, and the notebook `read_file` refuses.
NOT_IN_THE_TREE = ("state/", ".control/", ".memory/", ".util_outputs/", "runs/")


def _text_of(node: ast.expr) -> str:
    """One string expression as its TEXT, an f-string's substitutions standing as `{}`.

    An f-string is a `JoinedStr` of fragments, so reading `ast.Constant` alone cuts every marker
    at its first substitution — which is most of them, since a marker's whole point is the count
    it interpolates. `+` concatenation across lines is joined too.
    """
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else ""
    if isinstance(node, ast.JoinedStr):
        return "".join("{}" if isinstance(p, ast.FormattedValue) else _text_of(p)
                       for p in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _text_of(node.left) + _text_of(node.right)
    return ""


def _opens_a_marker(text: str) -> bool:
    return any(opener in text for opener in OPENERS)


def _markers(path: Path) -> list[str]:
    """Every string in `path` that writes a clip marker, WHOLE.

    The outermost string expression wins: a marker's count and route live in the concatenation
    around its opening fragment, so taking an inner node reads the marker as saying nothing.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[str] = []
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        text = _text_of(node) if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)) else ""
        if _opens_a_marker(text):
            found.append(text)       # outermost: its children are not walked
            continue
        stack.extend(ast.iter_child_nodes(node))
    return found


def _writers() -> dict[str, list[str]]:
    """Module (repo-relative, posix) → its markers, for every module that writes one."""
    out: dict[str, list[str]] = {}
    for path in sorted(SRC.rglob("*.py")):
        if marks := _markers(path):
            out[path.relative_to(SRC).as_posix()] = marks
    return out


def test_every_module_that_clips_is_in_the_inventory():
    """The fact nobody had: WHICH modules write this marker. A new one registers here — the
    place that states the shape — instead of being the sixth hand-written copy nobody counted.
    """
    assert set(_writers()) == set(INVENTORY), (
        "a module writes a clip marker and is not in this inventory (or the other way round): "
        "register it with what it clips and the route it names"
    )


@pytest.mark.parametrize("module", sorted(INVENTORY))
def test_every_marker_says_how_much_it_dropped(module):
    """Never a bare ellipsis. A reader who cannot tell whether three characters or three hundred
    rows went missing cannot tell a clip from the end of the text."""
    for marker in _writers()[module]:
        opener = next(o for o in OPENERS if o in marker)
        head = marker.split(opener, 1)[1]
        # A substitution is `{}` in an f-string and `{dropped}` in a `.format` template; both
        # are the count, and a marker carrying a literal number instead is as honest.
        assert "{" in head or any(ch.isdigit() for ch in head), (
            f"{module}: this marker says nothing about how much was dropped: {marker!r}"
        )


def test_an_exception_to_the_route_rule_carries_its_reason():
    """An undocumented exception reads exactly like an oversight, which is how an idiom drifts
    into five wordings in the first place."""
    for module, entry in INVENTORY.items():
        if not entry["route"]:
            assert entry.get("why_no_route"), (
                f"{module} names no route to the whole and gives no reason for it"
            )


@pytest.mark.parametrize("module", sorted(INVENTORY))
def test_a_repo_path_a_marker_names_is_one_that_exists(module):
    """F660's own rule, in its words: a marker names "only routes that exist" — and a marker's
    text is the one place a wrong path is invisible, because nothing ever resolves it. Checked
    over the marker's OWN text, since that is what a reader follows; a token existing per run or
    per instance is in `NOT_IN_THE_TREE`, and a substituted path (`{}`) names nothing to check.
    """
    for marker in _writers()[module]:
        for raw in marker.replace("`", " ").replace("(", " ").replace(")", " ").split():
            # TRAILING punctuation only: a leading dot is part of the path (`.memory/INDEX.md`),
            # and stripping it turns a real route into a missing one.
            token = raw.lstrip("([").rstrip(",.;:'\"]")
            if "/" not in token or "{" in token or "<" in token or token.startswith("/api/"):
                continue
            if token.startswith(NOT_IN_THE_TREE):
                continue
            assert (ROOT / token).exists(), (
                f"{module}: its marker sends the reader to {token!r}, which is nothing in this "
                f"tree — marker: {marker!r}"
            )


def test_the_home_of_the_idiom_says_so_in_its_own_header():
    """So a reader arriving at any copy can find the one that defines the shape."""
    header = (SRC / "engine" / "prompt" / "digesttail.py").read_text(
        encoding="utf-8").split('"""')[1]
    assert "HOME" in header and "clip" in header
