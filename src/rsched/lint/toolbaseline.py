"""The RATCHET under "prose names the capability, never a tool" — who is still allowed to.

`recipelint.tool_names` made the operator's standing order a real check, with a
deliberate asymmetry: a breach in LIBRARY prose fails the lint, a breach in a live RECIPE is
only a note. The reason was arithmetic — thirteen live recipes already named a tool, and
*"failing `rsched validate` for thirteen routines nobody asked to break would get the check
switched off in a week"*. That was right, and it left the note half with no floor: a fourteenth
recipe could acquire a tool name and nothing failed or even said so, which is a drift gate that
has quietly stopped moving.

So the order gets the shape `tests/size_ratchet.json` uses for file length, which met the same
arrival state (a standard everything violated): a BASELINE of who may still breach it and by how
much, under it nobody may cross, over it nobody may grow, and shrinking is one-way. A routine the
baseline does not name must have ZERO findings; one it names may never gain a finding, and an
entry whose routine has since been cleaned is itself a breach, so a cleaned recipe cannot
silently re-acquire its exemption.

MEASURED over the live fleet when this shipped, 33 installed recipes: **zero findings** —
every one of the thirteen (and the fourteen of the earlier reading) has since been rewritten. So
the baseline below is EMPTY, which is both the arithmetic and the whole point: the exemption that
justified the note half no longer has anyone in it, and from here the order binds every recipe
rather than thirteen being exempt by accident. Nothing fails on arrival because nothing breaches
it today.

Re-measure before adding an entry, and never add one to make a red go away: an entry is a
statement that a recipe is allowed to keep naming a tool, which is a decision about that
routine's prose, not about this check.
"""

from __future__ import annotations

from pathlib import Path

from . import recipelint

#: routine slug -> how many `tool_names` findings its recipe is still allowed to carry.
#: Empty: measured over the live fleet and nothing breaches the order (see above).
BASELINE: dict[str, int] = {}

#: What a `tool_names` finding reads like, so this module can tell one from the other recipe
#: notes without re-running the scan: `recipelint.tool_names` is the only producer.
_MARK = "names the tool "


def tool_notes(routine_dir: Path) -> list[str]:
    """Just this routine's TOOL-NAME findings, out of everything `recipe_notes` reports."""
    files, _ = recipelint.recipe_files(Path(routine_dir))
    return [note for rel, body in files.items()
            for note in recipelint.tool_names(body, filename=rel, subject="a recipe")]


def breaches(slug: str, routine_dir: Path) -> list[str]:
    """Every way this routine is OVER its baseline — empty for one within it.

    Two shapes, and the second is what keeps the ratchet one-way: more findings than the
    baseline allows, and a baseline entry for a recipe that no longer needs one.
    """
    allowed = int(BASELINE.get(slug, 0))
    notes = tool_notes(routine_dir)
    out = []
    if len(notes) > allowed:
        out += [f"{note} [over the tool-name baseline: {len(notes)} findings, {allowed} allowed]"
                for note in notes[allowed:]]
    if slug in BASELINE and len(notes) < allowed:
        out.append(f"main.md: the tool-name baseline still allows {slug} {allowed} findings and "
                   f"its recipe now has {len(notes)} — lower the entry in "
                   f"`workflows/toolbaseline.BASELINE` (delete it at zero) so the exemption "
                   f"cannot be spent again")
    return out
