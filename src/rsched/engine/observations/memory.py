"""Observations of the memory kinds, `memory_read` and `memory_write`.

The engine owns the index, and a landed write says it is complete rather than echoing the note:
a note's lines read back invite the model to keep editing it.
"""

from __future__ import annotations

from rsched.engine.memory import index, notegrep, runsearch

from .files import span

#: What every landed memory_write ends on.
_SAVED = " Saved — this write is complete; do not repeat it."


def memory_read(obs: dict) -> str:
    """A past-run search, a search inside one note, or one page of a note."""
    if obs.get("search") is not None:
        return runsearch.render(obs)
    if obs.get("grep") is not None:   # the words were searched INSIDE the named note
        return notegrep.render(obs)
    if obs.get("missing"):
        topics = ", ".join(obs.get("topics") or []) or "(none yet)"
        return (f"OBSERVATION (memory_read): no note named {obs['name']!r}. "
                f"Existing topics: {topics}.")
    # Two shapes, both ordinary: a paged read carries its span, and a read recorded before
    # paging existed carries only a line count. A transcript is immutable, so the older shape
    # is a permanent fact about older runs rather than a state that converges — a REPLAY must
    # render the note the run actually read.
    where = span(obs) if "start_line" in obs else f"{obs['lines']} lines"
    return f"OBSERVATION (memory_read {obs['name']}.md, {where}):\n{obs['content']}"


def memory_write(obs: dict) -> str:
    """What became of the note — refused and untouched, deleted, edited or saved."""
    if err := obs.get("error"):
        topics = (f" Existing topics: {', '.join(obs['topics']) or '(none yet)'}."
                  if "topics" in obs else "")
        return f"OBSERVATION (memory_write {obs.get('name')}.md NOT written): {err}{topics}"
    if obs.get("deleted"):
        fate = ("deleted and INDEX updated" if obs.get("existed")
                else "did not exist — nothing to delete")
        return f"OBSERVATION (memory_write): note {obs['name']}.md {fate}."
    over = (f" It is {obs['over_advised']} line(s) over the advised ~100 — when this topic "
            "next changes, split part of it into a new note." if obs.get("over_advised")
            else "")
    if meta := obs.get("meta"):
        # what was RECORDED: an unrenderable value is left out, so naming the kept set is how
        # a run learns one was dropped
        over += " INDEX line records " + ", ".join(
            f"stale after {meta['stale_after']}" if key == "stale_after"
            else index.verified_mark(meta[key]) for key in index.FIELDS
            if key in meta) + "."
    if obs.get("edited"):
        return (f"OBSERVATION (memory_write {obs['name']}.md, edit mode): replaced "
                f"{obs['replacements']} occurrence(s); the note is now {obs['lines']} "
                f"lines.{over}{_SAVED}")
    return (f"OBSERVATION (memory_write): note {obs['name']}.md "
            f"{'created' if obs.get('created') else 'revised'} ({obs['lines']} lines); "
            f"INDEX.md updated from 'about'.{over}{_SAVED}")


#: Action kind -> its renderer.
RENDERERS = {"memory_read": memory_read, "memory_write": memory_write}
