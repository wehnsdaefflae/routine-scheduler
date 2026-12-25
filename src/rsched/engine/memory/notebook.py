"""`memory_read` and `memory_write` — the notes a routine keeps in `.memory/`, by NAME.

The generic file kinds are refused inside `.memory/`, which is what lets the engine own INDEX.md:
every write updates the note and its line together. A note's SIZE is advice, never a refusal:
the write lands and its observation says how far over it is.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.paths import atomic_write
from rsched.engine.actions.anchoredit import anchor_edit
from rsched.engine.files import readwindow
from rsched.engine.loop.run_context import RunContext, work_dir

from . import index, memfields, notegrep, notereads, runsearch

#: The ADVISED size of one note.
MEMORY_NOTE_ADVISED_LINES = 100


def _note_page(name: str, path: Path, action: dict, **extra) -> dict:
    """One PAGE of a note, under read_file's own paging. The default is the whole note up to
    the line cap: a note is read to be quoted, split or anchor-edited verbatim, and this action
    is the only route to its text.
    """
    with path.open(encoding="utf-8", errors="replace") as fh:
        obs, count = readwindow.page(f"{name}.md", (ln.rstrip("\n") for ln in fh), action,
                                     default_lines=readwindow.MAX_LINES)
    del obs["path"]
    return {"kind": "memory_read", "name": name, "lines": count, **obs, **extra}


def do_memory_read(action: dict, ctx: RunContext) -> dict:
    """What `name` and `args` mean together: a `name` alone is that note, `args` alone searches
    the routine's past runs, and both search inside the note. The INDEX is served under the
    names the digest's pointer prints. A note read or searched is counted (`notereads`).
    """
    terms = " ".join(map(str, action["args"])) if action.get("args") else ""
    if terms and not action.get("name"):
        return runsearch.search(ctx.routine.dir, ctx.run_ts, terms)
    name = str(action["name"])          # the grammar refuses a read that addresses nothing
    mem_dir = work_dir(ctx) / ".memory"
    is_index = index.is_index_name(name)
    path = mem_dir / (index.FILE if is_index else f"{name}.md")
    if not path.is_file():
        return {"kind": "memory_read", "name": name, "missing": True,
                "topics": index.topics(mem_dir)}
    if not is_index:
        notereads.mark_read(ctx, mem_dir, name)
    if terms:
        return notegrep.find(name, path, terms)
    return _note_page(name, path, action, **({"index": True} if is_index else {}))


def do_memory_write(action: dict, ctx: RunContext) -> dict:
    """Write a note whole, patch it at an `anchor`, or `delete` it — and its INDEX line with it."""
    name = action["name"]
    out: dict = {"kind": "memory_write", "name": name}
    mem_dir = work_dir(ctx) / ".memory"
    path = mem_dir / f"{name}.md"
    if action.get("delete"):
        existed = path.is_file()
        if existed:
            path.unlink()
            index.remove(mem_dir, name)
        return {**out, "deleted": True, "existed": existed}
    mem_dir.mkdir(exist_ok=True)
    created = not path.exists()
    editing = action.get("anchor") is not None
    replacements = 0
    if editing:
        if created:
            return {**out, "error":
                    f"no note {name!r} exists to edit — pass 'content' (the whole note) and "
                    "'about' to create one", "topics": index.topics(mem_dir)}
        before = path.read_text(encoding="utf-8")
        text, problem = anchor_edit(
            before, action, current="the note",
            verbatim_from=f'{{"kind": "memory_read", "name": "{name}"}}',
            whole="'content' (the whole note)")
        if problem:
            return {**out, "error": problem}
        replacements = before.count(str(action["anchor"]))
    else:
        text = str(action["content"])
    text = text.rstrip() + "\n"
    atomic_write(path, text)
    meta = memfields.note_meta(action)
    about = action.get("about")
    if about is not None or meta:
        index.upsert(mem_dir, name, None if about is None else str(about), meta)
    elif not editing:
        index.remove(mem_dir, name)
    lines = len(text.splitlines())
    out.update(created=created, lines=lines)
    if meta:
        out["meta"] = meta      # what was recorded: an unrenderable value was left out
    if lines > MEMORY_NOTE_ADVISED_LINES:
        out["over_advised"] = lines - MEMORY_NOTE_ADVISED_LINES
    if editing:
        out.update(edited=True, replacements=replacements)
    return out
