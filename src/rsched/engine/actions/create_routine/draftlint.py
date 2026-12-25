"""Does a routine DRAFT name a path the engine owns?

Otherwise a new routine meets the write refusal on its FIRST run, while seeding state, with its
own Done-when lines pointing at a file that cannot exist. Run on the draft, where the recipe can
still be reworded for free. It WARNS and never refuses: the draft exists to be shown and
corrected, and the write-time refusal is unchanged — this is an earlier reading, not a second
gate. The paths come from the seal table's own constants, never restated.
"""

from __future__ import annotations

import re

from rsched.fleet.jobs import JOBS_FILE
from rsched.sandbox import sealednames, sealtable

#: Every path a generic file action may not write, each with what owns it instead. The jobs
#: file is always among them: a draft cannot know whether the routine will keep jobs. The last
#: two are reserved outside the seal table's store rows.
_RESERVED: dict[str, str] = {
    sealednames.OBLIGATIONS_FILE: sealtable.OBLIGATIONS_REFUSAL,
    sealednames.LEDGER_FILE: sealtable.LEDGER_REFUSAL,
    sealednames.LEDGER_ARCHIVE_DIR: sealtable.LEDGER_ARCHIVE_REFUSAL,
    JOBS_FILE: sealtable.JOBS_REFUSAL,
    ".memory/": ("the memory store is reached only through the `memory_read` / `memory_write` "
                 "actions — `read_file` and `write_file` are refused on those paths"),
    "routine.yaml": ("a routine's config is the user's: a run proposes a change with "
                     "`ask_user` + `config_patch`, it never writes this file"),
}


def _mentions(text: str, path: str) -> int:
    """How many times `text` names `path`, counting a mention however it is written.

    A substring match at a word-ish boundary (not an exact token): a false positive costs one
    preview sentence, a miss costs a routine's first run.
    """
    pattern = re.escape(path.rstrip("/"))
    return len(re.findall(rf"(?<![\w/.-]){pattern}", text))


def findings(*parts: object) -> list[dict]:
    """The reserved paths this draft names, with the count and what owns each.

    `parts` carry the draft's prose (instruction, `done_when`, `never`, …), scanned as one text.
    Returns `[]` for a clean draft.
    """
    text = "\n".join(str(p) for p in parts if p)
    if not text:
        return []
    out: list[dict] = []
    for path, owner in _RESERVED.items():
        if count := _mentions(text, path):
            out.append({"path": path, "mentions": count, "owned_by": owner})
    return out


def preview_keys(draft: dict) -> dict:
    """The keys this lint contributes to the draft/preview observation — `{}` when it is clean.

    Spliced into the preview: `reserved_paths` as data, `reserved_warning` as the sentence a
    model reads.
    """
    found = findings(draft.get("instruction"), draft.get("done_when"), draft.get("never"),
                     draft.get("setup"), draft.get("finish_line"))
    return {"reserved_paths": found, "reserved_warning": warning(found)} if found else {}


def warning(found: list[dict]) -> str:
    """The sentence the preview carries — what was named, and what to do about it.

    It addresses the drafting run and says creation is NOT blocked, so it is not read as a veto.
    """
    if not found:
        return ""
    named = ", ".join(f"{f['path']} ({f['mentions']}x)" for f in found)
    return (f"RESERVED PATHS NAMED IN THIS DRAFT: {named}. The engine owns these, and a generic "
            "`write_file` / `edit_file` / `delete` on one is REFUSED at run time — which a new "
            "routine discovers on its FIRST run, while seeding state, with no prior state to "
            "fall back on and its own Done when pointing at a file that cannot exist (D281). "
            "Nothing is blocked here: reword the recipe before you confirm, or confirm as it "
            "stands and the routine will meet the refusal. Each path's owner: "
            + " · ".join(f"{f['path']} — {f['owned_by']}" for f in found))
