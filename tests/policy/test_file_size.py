"""The 500-line cap on source and console files: a backstop against a module that grew a second
job, never the tool that decides where a module boundary goes. The few files still over it are
held shrink-only in `size_ratchet.json` until they are reworked, and that list only ever empties.
"""

import json
import sys
from pathlib import Path

import pytest

BAR = 500
ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).with_name("size_ratchet.json")
UPDATE_COMMAND = "python tests/policy/test_file_size.py --update"

#: (directory, glob) pairs the bar governs.
COVERED: tuple[tuple[str, str], ...] = (
    ("src", "*.py"),
    ("static", "*.js"),
    ("static", "*.css"),
)
SKIP_PARTS = frozenset({"__pycache__", ".pytest_cache", "node_modules", ".venv"})


class RatchetRefusedError(Exception):
    """`--update` was asked to launder a violation. Ceilings only ever go down."""


def line_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8", errors="surrogateescape").splitlines())


def measure(root: Path = ROOT) -> dict[str, int]:
    """Every governed file's length, keyed by its repo-relative POSIX path."""
    sizes: dict[str, int] = {}
    for sub, pattern in COVERED:
        base = root / sub
        if not base.is_dir():
            continue
        for path in sorted(base.rglob(pattern)):
            rel = path.relative_to(root)
            if not path.is_file() or SKIP_PARTS.intersection(rel.parts):
                continue
            sizes[rel.as_posix()] = line_count(path)
    return sizes


def load_baseline(path: Path = BASELINE_PATH) -> dict[str, int]:
    if not path.exists():
        # Regenerating it from the tree would baseline every current violation, so there is no
        # such command: the file is history and belongs in git.
        pytest.fail(f"{path.name} is missing — the size ratchet has no ceilings to enforce. "
                    f"Restore it from git; it cannot be regenerated from the tree, because that "
                    f"would silently accept whatever the tree looks like today.")
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {str(rel): int(lines) for rel, lines in raw["over_the_bar"].items()}


def violations(measured: dict[str, int], baseline: dict[str, int]) -> list[str]:
    """One sentence per breach of the three rules — the number, the delta, and what to do."""
    found: list[str] = []
    for rel, lines in sorted(measured.items()):
        ceiling = baseline.get(rel)
        if ceiling is None:
            if lines > BAR:
                found.append(
                    f"{rel} CROSSED the bar: {lines} lines (> {BAR}). Split it along a "
                    f"responsibility it already has — the ratchet cannot be extended to cover a "
                    f"new file, and {UPDATE_COMMAND} refuses to try.")
        elif lines > ceiling:
            found.append(
                f"{rel} GREW: {lines} lines against a ceiling of {ceiling} (+{lines - ceiling}). "
                f"A file over the bar may only shrink — put the addition in its own file.")
        elif lines < ceiling and lines <= BAR:
            found.append(
                f"{rel} is back UNDER the bar at {lines} lines (ceiling was {ceiling}) — good. "
                f"Drop its entry with `{UPDATE_COMMAND}`; it can never be over the bar again.")
        elif lines < ceiling:
            found.append(
                f"{rel} SHRANK to {lines} lines (ceiling {ceiling}) — good. Tighten the ceiling "
                f"with `{UPDATE_COMMAND}`, or the {ceiling - lines} lines it lost become "
                f"permission to re-grow.")
    found.extend(
        f"{rel} has a ceiling of {baseline[rel]} and no longer exists (deleted, renamed or "
        f"moved out of the governed set). Run `{UPDATE_COMMAND}`."
        for rel in sorted(set(baseline) - set(measured)))
    return found


def tightened(measured: dict[str, int], baseline: dict[str, int]) -> dict[str, int]:
    """The next baseline: every ceiling lowered to what the tree now is, nothing raised, nothing
    added. It REFUSES rather than launder a violation — that refusal is what makes the ratchet
    more than a record of whatever the tree happens to look like."""
    for rel, lines in sorted(measured.items()):
        ceiling = baseline.get(rel)
        if ceiling is None and lines > BAR:
            raise RatchetRefusedError(
                f"{rel} is {lines} lines and has no ceiling. A file that crossed the bar is a "
                f"file to split, not to baseline.")
        if ceiling is not None and lines > ceiling:
            raise RatchetRefusedError(
                f"{rel} is {lines} lines against a ceiling of {ceiling}. Growth is never "
                f"baselined; shrink the file or move the addition out.")
    return {rel: min(ceiling, measured[rel])
            for rel, ceiling in sorted(baseline.items())
            if rel in measured and measured[rel] > BAR}


# ---- the gate ----------------------------------------------------------------------------

def test_the_tree_is_within_the_size_ratchet():
    found = violations(measure(), load_baseline())
    assert not found, (
        f"the {BAR}-line cap (CLAUDE.md Standards), {len(found)} breach(es):\n  "
        + "\n  ".join(found))


def test_the_baseline_declares_the_bar_this_gate_enforces():
    """Two numbers for one bar is how a gate starts enforcing something nobody decided."""
    raw = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert raw["bar"] == BAR


def test_every_ceiling_is_over_the_bar():
    """An entry at or under the bar would be a file exempted from rule 1 for good."""
    baseline = load_baseline()
    assert [rel for rel, lines in baseline.items() if lines <= BAR] == []


# ---- the rules, on synthetic trees ---------------------------------------------------------

@pytest.mark.parametrize(("lines", "ceiling", "says"), [
    (BAR, None, []),
    (BAR + 1, None, ["CROSSED"]),
    (BAR + 100, BAR + 100, []),
    (BAR + 101, BAR + 100, ["GREW", "+1"]),
    (BAR + 99, BAR + 100, ["SHRANK", UPDATE_COMMAND]),
    (BAR, BAR + 100, ["back UNDER", UPDATE_COMMAND]),
    (None, BAR + 100, ["no longer exists", UPDATE_COMMAND]),
], ids=["at the bar", "crossed", "at its ceiling", "grew", "shrank", "back under", "gone"])
def test_a_file_is_judged_against_its_ceiling_or_the_bar(lines, ceiling, says):
    """Each breach is one sentence that says what happened and what to do about it."""
    rel = "src/a.py"
    found = violations({} if lines is None else {rel: lines},
                       {} if ceiling is None else {rel: ceiling})
    assert len(found) == bool(says)
    assert all(word in found[0] for word in says)


def test_only_source_and_console_code_is_governed(tmp_path):
    for rel in ("src/p/a.py", "static/v/b.js", "static/c.css", "src/p/notes.md", "tests/t.py",
                "static/node_modules/x.js"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("one\ntwo\n", encoding="utf-8")
    assert measure(tmp_path) == {"src/p/a.py": 2, "static/v/b.js": 2, "static/c.css": 2}


# ---- the updater cannot launder a violation ----------------------------------------------

@pytest.mark.parametrize(("lines", "baseline", "why"), [
    (BAR + 1, {}, "file to split"),
    (BAR + 101, {"src/a.py": BAR + 100}, "never baselined"),
])
def test_update_refuses_to_launder_a_violation(lines, baseline, why):
    with pytest.raises(RatchetRefusedError, match=why):
        tightened({"src/a.py": lines}, baseline)


def test_update_lowers_ceilings_drops_what_came_under_and_forgets_what_is_gone():
    out = tightened({"src/a.py": BAR + 50, "src/b.py": BAR, "src/c.py": 10},
                    {"src/a.py": BAR + 100, "src/b.py": BAR + 100, "src/gone.py": BAR + 100})
    assert out == {"src/a.py": BAR + 50}


if __name__ == "__main__":
    if sys.argv[1:] != ["--update"]:
        sys.stderr.write(f"usage: {UPDATE_COMMAND}\n")
        raise SystemExit(2)
    document = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    try:
        document["over_the_bar"] = tightened(measure(), load_baseline())
    except RatchetRefusedError as refusal:
        sys.stderr.write(f"REFUSED: {refusal}\n")
        raise SystemExit(1) from None
    BASELINE_PATH.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(f"{BASELINE_PATH.name}: {len(document['over_the_bar'])} files over the "
                     f"{BAR}-line bar\n")
