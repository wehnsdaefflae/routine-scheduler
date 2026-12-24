"""A routine's STAGES, read from its recipe: the `stages/` modules, the order `main.md` puts them
in, and each file's heading outline.

The concept is a PHASE and `stages/` is only the file layout it is derived from: the modules ARE
the phases, so every routine that has some has a diagram and nothing is inferred from prose.
What a run DID in each phase is `readmodels/run_view/phases.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

STAGES_DIR = "stages"
#: The most phases a graph shows; a diagram with more columns is unreadable. The cut falls on the
#: end of the recipe's own order, so what stays is its spine.
MAX_PHASES = 16

#: Stripped before mentions are ranked: `main.md`'s frontmatter lists every module
#: alphabetically and would pose as each one's first mention.
_FRONTMATTER = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.DOTALL)
#: A numbered item (`1.`, `1b.`) or an arrow — the two ways a recipe states its order.
_ITEM = re.compile(r"^\s*\d+[a-z]?[.)]\s")
_ARROW = re.compile(r"→|->")
_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*$")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _body(main_md: str) -> str:
    return _FRONTMATTER.sub("", main_md, count=1).lower()


def _files(routine_dir: Path) -> dict[str, Path]:
    """The routine's stage modules by name; empty when it has none."""
    return {p.stem: p for p in (routine_dir / STAGES_DIR).glob("*.md")}


def _mention(stem: str, suffix: str = r"(?![a-z0-9-])") -> str:
    """The pattern for a module's name with word-ish boundaries, so a short name never matches
    inside a longer one (`act` in `practices` or `act-apply-fixes`).
    """
    return rf"(?<![a-z0-9-]){re.escape(stem.lower())}{suffix}"


def module_rank(main_md: str, stem: str) -> tuple[int, int]:
    """Where `main.md` first references the module, as a sort key. A `<stem>.md` file reference
    outranks a plain mention, since recipes route by file and intro prose only name-drops; a
    module never mentioned sorts last.
    """
    body = _body(main_md)
    if m := re.search(_mention(stem, r"\.md"), body):
        return (0, m.start())
    if m := re.search(_mention(stem), body):
        return (1, m.start())
    return (2, 0)


def _named(text: str, stems: list[str]) -> list[str]:
    """The stems `text` names, in the order it first names them."""
    found = [(m.start(), stem) for stem in stems if (m := re.search(_mention(stem), text))]
    return [stem for _pos, stem in sorted(found)]


def _sequences(body: str, stems: list[str]) -> list[list[str]]:
    """Every order the recipe STATES: each numbered list, whose items contribute the stages they
    name with their continuation lines included, and each arrow chain outside a list, carried
    across a line that ends on an arrow. A blank or indented line continues a list; a heading or
    unindented prose ends it. Prose that merely mentions a stage states no order.
    """
    out: list[list[str]] = []
    items: list[str] = []
    chain = ""

    def close_list() -> None:
        listed: list[str] = []
        for item in items:
            listed += [s for s in _named(item, stems) if s not in listed]
        if listed:
            out.append(listed)
        items.clear()

    for line in [*body.splitlines(), "#"]:
        if _ITEM.match(line):
            items.append(line)
            continue
        if items and (not line.strip() or line[0].isspace()):
            items[-1] += " " + line
            continue
        close_list()
        if _ARROW.search(line) or chain.rstrip().endswith(("→", "->")):
            chain += " " + line
        elif chain:
            out.append(_named(chain, stems))
            chain = ""
    return out


def declared_order(main_md: str, stems: list[str]) -> list[str]:
    """The stage order `main.md` STATES: its numbered list or its arrow chain, whichever names
    the most stages, the first of equals. Stages it does not name follow by `module_rank`.

    First mention alone is not the order: an intro paragraph naming a late stage ahead of the
    flow list would make every run read as moving backwards.
    """
    best = max(_sequences(_body(main_md), stems), key=len, default=[])
    if len(best) < 2:
        best = []
    rest = sorted((s for s in stems if s not in best), key=lambda s: (module_rank(main_md, s), s))
    return [*best, *rest]


def _first_heading(path: Path) -> str:
    """The module's leading `# …` heading — its node's tooltip; "" when prose comes first."""
    for line in _read(path).splitlines():
        if m := _HEADING.match(line):
            return m.group(2).strip().strip("`")[:160]
        if line.strip():
            return ""
    return ""


def stage_phases(routine_dir: Path) -> list[dict]:
    """`[{name, desc}]`: one phase per stage module, in the recipe's order."""
    files = _files(routine_dir)
    order = declared_order(_read(routine_dir / "main.md"), sorted(files))
    return [{"name": stem, "desc": _first_heading(files[stem])} for stem in order[:MAX_PHASES]]


def stage_coverage(routine_dir: Path, entered: list[str],
                   recorded: list[str] | None = None) -> dict:
    """What the recipe DECLARES against what a run worked: `{declared, entered, skipped}`, each
    in the recipe's order. A recipe with no stage modules gets three empty lists.

    Two signals count as working a stage: `entered`, the modules the run READ, and `recorded`,
    the phases it wrote for itself — a model that already holds the recipe works a stage without
    re-reading it. A name the recipe no longer declares is not evidence about it.
    """
    declared = [s["name"] for s in stage_phases(routine_dir)]
    seen = set(entered) | set(recorded or ())
    return {"declared": declared,
            "entered": [name for name in declared if name in seen],
            "skipped": [name for name in declared if name not in seen]}


def outline(md_text: str) -> list[dict]:
    """`[{level, text}]` for a recipe file's ## / ### / #### headings. A fenced block is skipped,
    so a comment in a pattern's Python never poses as a section.
    """
    out: list[dict] = []
    in_fence = False
    for line in md_text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING.match(line)
        if m and 2 <= len(m.group(1)) <= 4:
            out.append({"level": len(m.group(1)), "text": m.group(2).strip().strip("`")})
    return out


def recipe_tree(routine_dir: Path) -> dict:
    """The recipe as a navigable tree: `main.md` and its stage modules by first mention, each
    with its heading outline.
    """
    main_md = _read(routine_dir / "main.md")
    files = _files(routine_dir)
    return {
        "main": {"path": "main.md", "name": "main", "outline": outline(main_md)},
        "stages": [{"path": f"{STAGES_DIR}/{files[stem].name}", "name": stem,
                    "outline": outline(_read(files[stem]))}
                   for stem in sorted(files, key=lambda s: (module_rank(main_md, s), s))],
    }
