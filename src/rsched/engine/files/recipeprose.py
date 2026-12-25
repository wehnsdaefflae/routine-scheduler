"""The RECIPE PROSE GATE — a recipe names the CAPABILITY it needs, never a tool.

Every other check of that order reports after the fact; the write is the one moment its author can
still fix it for free, so a write that INTRODUCES a tool name is refused there. The check itself is
`lint/toolnames.py`'s: it matches the call form, so a document ABOUT a tool may name it. A breach
that was already in the file never blocks a write, or its repair would be refused too.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.library.stages import STAGES_DIR
from rsched.lint import toolnames

#: The tool a finding names: two findings about one tool are one breach, wherever it stands.
_TOOL = re.compile(r"names the tool `([^`]*)`")


def is_recipe(path: Path) -> bool:
    """Is this path a recipe document — a `main.md`, or a markdown file in a `stages/` dir?"""
    return path.suffix.lower() == ".md" and (path.name == "main.md"
                                             or path.parent.name == STAGES_DIR)


def refusal(path: Path, before: str, after: str) -> str | None:
    """Why this recipe write must be refused, or None to let it through. `before`/`after` are
    the document's whole text either side of the change; a new file's `before` is empty.
    """
    if not is_recipe(path):
        return None
    name = path.name if path.name == "main.md" else f"{STAGES_DIR}/{path.name}"
    try:
        was = {_tool(f) for f in toolnames.tool_names(before, filename=name, subject="a recipe")}
        new = [f for f in toolnames.tool_names(after, filename=name, subject="a recipe")
               if _tool(f) not in was]
    except Exception:                  # a lint defect may not stop a run from writing
        return None
    if not new:
        return None
    return ("REFUSED — this recipe would name a tool, which the operator's standing order "
            "forbids: an instruction names the CAPABILITY it needs, never the instrument. The "
            "file is UNCHANGED on disk. " + " ".join(new) + " Rewrite the step to say what it "
            "needs doing (a service or protocol name is fine) and let the run discover the "
            "tool from the live catalog, which is current by construction while a document "
            "naming one goes stale under it.")


def _tool(finding: str) -> str:
    found = _TOOL.search(finding)
    return found[1] if found else ""
