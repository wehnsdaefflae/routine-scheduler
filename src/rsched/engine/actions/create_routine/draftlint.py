"""Does a routine DRAFT promise the new routine something it will not have?

Two kinds of promise, both read on the DRAFT, where the recipe can still be reworded for free,
and both WARNING and never refusing: the draft exists to be shown and corrected, and the
run-time refusal is unchanged — this is an earlier reading, not a second gate.

* A PATH the engine owns. Otherwise the new routine meets the write refusal on its FIRST run,
  while seeding state, with its own Done-when lines pointing at a file that cannot exist. The
  paths come from the seal table's own constants, never restated.
* A MEMORY NOTE the creating run holds. Creating a routine copies no note, so a recipe that
  opens by telling the routine to read one — and asserts what is in it — is false on that first
  run, and the facts are re-earned at the cost of a whole run.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.engine.memory import index as memory_index
from rsched.fleet.jobs import STORE_DIR
from rsched.sandbox import sealednames, sealtable

from . import carrynotes

#: Every path a generic file action may not write, each with what owns it instead. The jobs
#: file is always among them: a draft cannot know whether the routine will keep jobs. The last
#: two are reserved outside the seal table's store rows.
_RESERVED: dict[str, str] = {
    sealednames.OBLIGATIONS_FILE: sealtable.OBLIGATIONS_REFUSAL,
    sealednames.LEDGER_FILE: sealtable.LEDGER_REFUSAL,
    sealednames.LEDGER_ARCHIVE_DIR: sealtable.LEDGER_ARCHIVE_REFUSAL,
    f"{STORE_DIR}/": sealtable.JOBS_REFUSAL,
    ".memory/": ("the memory store is reached only through the `memory_read` / `memory_write` "
                 "actions — `read_file` and `write_file` are refused on those paths"),
    "routine.yaml": ("a routine's config is the user's: a run proposes a change with "
                     "`ask_user` + `config_patch`, it never writes this file"),
}

#: The directory a run's notes live in, under wherever its relative paths resolve. One name,
#: owned by the module that COPIES notes, so the lint and the carry cannot read different dirs.
MEM_DIRNAME = carrynotes.MEM_DIRNAME


def _text(*parts: object) -> str:
    """The draft's prose as one text — every field carrying any, lists flattened by `str`."""
    return "\n".join(str(p) for p in parts if p)


def _mentions(text: str, path: str) -> int:
    """How many times `text` names `path`, counting a mention however it is written.

    A substring match at a word-ish boundary (not an exact token): a false positive costs one
    preview sentence, a miss costs a routine's first run.
    """
    pattern = re.escape(path.rstrip("/"))
    return len(re.findall(rf"(?<![\w/.-]){pattern}", text))


def _cited(text: str, topic: str) -> int:
    """How many times `text` cites the memory note `topic`, by the two shapes a recipe uses.

    A SLUG-SHAPED topic (it has a hyphen) is matched bare: no ordinary sentence contains
    `ds4-steamlink-batocera-switching`. A one-word topic — `people`, `sources`, `browser` — is
    matched only where it is MARKED as a name (backticked, quoted, or written with its `.md`),
    because matching those bare would warn about every draft using the English word, and a lint
    that cries wolf is skipped whole.
    """
    esc = re.escape(topic)
    if "-" in topic:
        return len(re.findall(rf"(?<![\w/.-]){esc}(?![\w-])", text))
    return len(re.findall(rf"[`\"']{esc}(?:\.md)?[`\"']|(?<![\w-]){esc}\.md\b", text))


def findings(*parts: object) -> list[dict]:
    """The reserved paths this draft names, with the count and what owns each.

    `parts` carry the draft's prose (instruction, `done_when`, `never`, …), scanned as one text.
    Returns `[]` for a clean draft.
    """
    text = _text(*parts)
    if not text:
        return []
    out: list[dict] = []
    for path, owner in _RESERVED.items():
        if count := _mentions(text, path):
            out.append({"path": path, "mentions": count, "owned_by": owner})
    return out


def memory_findings(mem_dir: Path | None, *parts: object,
                    carried: list[str] | None = None) -> list[dict]:
    """The notes of `mem_dir` — the CREATING run's own notebook — that this draft's prose names
    and does NOT carry.

    `[]` when the creator keeps no notes, which is the common case: there is nothing to promise
    the new routine then. A note the draft CARRIES is spared: the warning exists for knowledge
    that will not arrive, and warning about a note correctly brought along teaches its reader to
    skip the sentence (D356).
    """
    text = _text(*parts)
    if not text or mem_dir is None or not mem_dir.is_dir():
        return []
    taken = set(carried or ())
    return [{"note": topic, "mentions": count}
            for topic in memory_index.topics(mem_dir)
            if topic not in taken and (count := _cited(text, topic))]


def preview_keys(draft: dict, mem_dir: Path | None = None) -> dict:
    """The keys this lint contributes to the draft/preview observation — `{}` when it is clean.

    Spliced into the preview: `reserved_paths` / `memory_notes` as data, `reserved_warning` /
    `memory_warning` as the sentences a model reads. `mem_dir` is the creating run's own
    notebook; omitted, the memory half is simply not read.
    """
    parts = (draft.get("instruction"), draft.get("done_when"), draft.get("never"),
             draft.get("setup"), draft.get("finish_line"))
    carried = carrynotes.requested(draft.get("carry_notes"))
    keys: dict = {}
    if found := findings(*parts):
        keys |= {"reserved_paths": found, "reserved_warning": warning(found)}
    if notes := memory_findings(mem_dir, *parts, carried=carried):
        keys |= {"memory_notes": notes, "memory_warning": memory_warning(notes)}
    if carried:
        keys |= carry_keys(mem_dir, carried)
    return keys


def carry_keys(mem_dir: Path | None, carried: list[str]) -> dict:
    """What the preview says about the notes this draft CARRIES: which ones will be copied, and
    which the creating run does not hold — read here, while the draft can still be corrected for
    free, rather than on the new routine's first run.
    """
    held = set(memory_index.topics(mem_dir)) if mem_dir is not None and mem_dir.is_dir() else set()
    absent = [topic for topic in carried if topic not in held]
    keys: dict = {"memory_notes_carried": carried}
    if absent:
        keys["memory_notes_absent"] = absent
        keys["memory_carry_warning"] = (
            "NAMED TO CARRY BUT NOT IN YOUR NOTEBOOK: " + ", ".join(absent) + ". Nothing is "
            "blocked: creation goes ahead and those notes simply do not arrive. Check the "
            "topic against your own `.memory/` index, or drop the name and put what the "
            "routine needs into the instruction.")
    return keys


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
            "fall back on and its own Done when pointing at a file that cannot exist. "
            "Nothing is blocked here: reword the recipe before you confirm, or confirm as it "
            "stands and the routine will meet the refusal. Each path's owner: "
            + " · ".join(f"{f['path']} — {f['owned_by']}" for f in found))


def memory_warning(found: list[dict]) -> str:
    """The sentence for the notes a draft names — whose they are, and where the facts must go.

    Like `warning`, it blocks nothing: a draft may legitimately tell the new routine to EARN
    the note. What it must not do is assert the note is already there.
    """
    if not found:
        return ""
    named = ", ".join(f"{f['note']} ({f['mentions']}x)" for f in found)
    return (f"MEMORY NOTES NAMED IN THIS DRAFT: {named}. Those notes are YOURS, and creating a "
            "routine copies none of them: the new routine's notebook is EMPTY on its FIRST "
            "run, so every claim this recipe makes about what one of them already holds is "
            "false there, and the facts are re-earned at the cost of that run. Nothing is "
            "blocked here: put what the routine actually needs INTO the instruction, or have "
            "the instruction say the note must be established during the first run and written "
            "before it ends — so the recipe is true on the day it first fires.")
