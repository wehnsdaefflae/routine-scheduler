"""Observation wording for the FILE and curated-store kinds.

These are the run's ordinary senses, so their wording carries the things a model gets wrong
without them: which paths a batched read actually returned, that a write was grounded (or why
it was refused), the anchor that failed to match on an edit, and — for `.memory/` and the rule
library — that the engine owns the index.
"""

from __future__ import annotations

from rsched.engine.actions import thenscript
from rsched.engine.files import docread, readwindow
from rsched.engine.memory import notegrep, notemeta, runsearch

#: What every landed memory_write ends on: a write answered with the note's state invites the
#: model to "find more to fix" next turn, so the note's lines are deliberately NOT echoed.
_SAVED = " Saved — this write is complete; do not repeat it."


def _with_script(obs: dict) -> str:
    """A write or edit that carried a script (`then_script`, engine/actions/thenscript.py): the
    change in its own words, then the script in ITS own words — each renderer stays the one place
    its kind is worded.
    """
    from .observations import format_observation
    change = format_observation({k: v for k, v in obs.items()
                                 if k not in (thenscript.FIELD, thenscript.SKIPPED)})
    if skipped := obs.get(thenscript.SKIPPED):
        return f"{change}\n[then_script NOT run] {skipped}"
    return f"{change}\n{format_observation(obs[thenscript.FIELD])}"


def _span(f: dict) -> str:
    """`lines 1-200 of 412` (a capped `max_lines` says so) — or, for a directory read,
    `directory listing, entries 1-8 of 8`: the model must know it got a LISTING (which grounds
    a delete of the tree), not a file. A read that entered its first line part-way
    (`start_char`) says where. A CONVERTED document
    (docread.py) leads with that: the lines are the Markdown's, its layout is approximate, and
    the pages without a text layer were not transcribed — none of which the text shows.
    """
    unit = "directory listing, entries" if f.get("directory") else "lines"
    entered = f", line {f['start_line']} from char {f['start_char']}" if f.get("start_char") else ""
    span = f"{unit} {f['start_line']}-{f['end_line']} of {f['total_lines']}{entered}"
    if asked := f.get("max_lines_capped"):
        span += f"; max_lines {asked} was served as {readwindow.MAX_LINES}, a read's most"
    return f"{docread.clause(f['converted'])}; {span}" if f.get("converted") else span


def format_files(obs: dict, kind: str) -> str | None:  # noqa: C901, PLR0911, PLR0912 — one flat renderer per module, by design: observation wording is PROMPT SURFACE (docs/prompt-anatomy.md) and every branch is a distinct string for a distinct kind. Collapsing them would scatter a kind's wording, which is exactly what this shape exists to prevent.
    """Wording for this module's kinds; None when `kind` is not one of them."""
    if kind in thenscript.HOSTS and (thenscript.FIELD in obs or thenscript.SKIPPED in obs):
        return _with_script(obs)
    if kind == "read_file":
        if obs.get("files") is not None:  # batched multi-path read
            parts = []
            for f in obs["files"]:
                if f.get("error"):
                    parts.append(f"--- {f['path']} FAILED: {f['error']}")
                else:
                    parts.append(f"--- {f['path']} ({_span(f)}) ---\n{f['content']}")
            return f"OBSERVATION (read_file, {len(obs['files'])} files):\n" + "\n\n".join(parts)
        if err := obs.get("error"):
            return f"OBSERVATION (read_file {obs.get('path')} FAILED): {err}"
        joint = " — " if obs.get("converted") else ", "
        return f"OBSERVATION (read_file {obs['path']}{joint}{_span(obs)}):\n{obs['content']}"
    if kind == "view_image":
        parts = []
        for f in obs.get("files", []):
            if f.get("error"):
                # A failed view must read as a failure and invite nothing. An oversize file
                # keeps its measurement: downscaling it is the actionable fact.
                why = f" It was also {f['oversize']}." if f.get("oversize") else ""
                parts.append(f"--- {f['path']} NOT SHOWN — {f['error']}. You have not seen this "
                             f"file: describe nothing from it.{why}")
            elif f.get("native") and obs.get("media_replayed"):
                # On RESUME the image is not re-attached (the replay is text-only), so "look at
                # it now" would point at what is not there.
                parts.append(f"--- {f['path']} ({f['media_type']}) — was shown to an EARLIER "
                             "leg of this run and is NOT in this prompt; view_image it again "
                             "if you need to see it.")
            elif f.get("native"):
                parts.append(f"--- {f['path']} ({f['media_type']}) — shown to you below; "
                             "look at it now.")
            elif f.get("via") == "vision-util" and f.get("oversize"):
                # The model CAN see images — this one was too big to send; the size and limit
                # let the run downscale and look properly.
                parts.append(f"--- {f['path']} (described by the vision util — TOO LARGE to show "
                             f"you directly: {f['oversize']}):\n{f.get('text', '')}")
            elif f.get("via") == "vision-util":
                parts.append(f"--- {f['path']} (described by the vision util — this run's model "
                             f"can't view it directly):\n{f.get('text', '')}")
            else:
                parts.append(f"--- {f['path']}: (no result)")
        if obs.get("media"):
            head = "OBSERVATION (view_image — image(s) attached below for you to see):"
        elif obs.get("media_replayed"):
            head = "OBSERVATION (view_image — image(s) shown to an earlier leg of this run):"
        else:
            head = "OBSERVATION (view_image):"
        return head + "\n" + "\n\n".join(parts)
    if kind == "write_file":
        if err := obs.get("error"):
            return f"OBSERVATION (write_file {obs.get('path')} FAILED): {err}"
        base = f"OBSERVATION (write_file): wrote {obs['bytes']} bytes to {obs['path']}"
        # Byte counts are blind to a body the generation stopped inside; a format that should
        # parse and does not is named here, on the turn it was written.
        warn = (f"\nWARNING — the body just written {obs['unparsed']}. A reply cut off "
                "mid-generation lands exactly like this: treat the file as possibly incomplete "
                "and write it again whole rather than reading this as a finished file."
                if obs.get("unparsed") else "")
        if obs.get("append"):
            size = obs.get("size")
            # a record-per-line file's missing separator was added — said, because the next
            # append would otherwise merge into this record
            fixed = (" — a trailing newline was added, since this file is one record per line"
                     if obs.get("terminated") else "")
            # show the resulting total so a silent overwrite (size == bytes) is visible
            return base + (f" (appended; file now {size} bytes{fixed})" if size is not None
                           else f" (appended{fixed})") + warn
        return base + warn
    if kind == "edit_file":
        if err := obs.get("error"):
            return f"OBSERVATION (edit_file {obs.get('path')} FAILED): {err}"
        return (f"OBSERVATION (edit_file): replaced {obs['replacements']} occurrence(s) in "
                f"{obs['path']} (now {obs['bytes']} bytes)")
    if kind == "memory_read":
        if obs.get("search") is not None:
            return runsearch.render(obs)
        if obs.get("grep") is not None:   # the words were searched INSIDE the named note
            return notegrep.render(obs)
        if obs.get("missing"):
            topics = ", ".join(obs.get("topics") or []) or "(none yet)"
            return (f"OBSERVATION (memory_read): no note named {obs['name']!r}. "
                    f"Existing topics: {topics}.")
        # the SPAN, not a bare line count: a note is paged like a file (memops._note_page), so
        # a run must be able to tell a whole note from its first page
        # MIGRATION(expires=2027-01-08): a note read before paging carries only `lines`;
        # archived runs older than that rotate out of `runs/` by then, and a replay of one
        # must render the note it read rather than the floor's one line.
        span = _span(obs) if "start_line" in obs else f"{obs['lines']} lines"
        return f"OBSERVATION (memory_read {obs['name']}.md, {span}):\n{obs['content']}"
    if kind == "read_rule":
        if obs["name"] == "list":
            rows = "\n".join(f"- {r['slug']}{' (binds you)' if r['held'] else ''}: "
                             f"{r['summary']}" for r in obs["rules"]) or "(library is empty)"
            return ("OBSERVATION (read_rule list) — general rules in the shared library. One you "
                    "do not hold applies to THIS run only; which rules bind you is the user's "
                    f"call:\n{rows}")
        if obs.get("missing"):
            avail = ", ".join(obs.get("available") or []) or "(none)"
            return (f"OBSERVATION (read_rule): no rule named {obs['name']!r}. "
                    f"Available: {avail}.")
        binds = (" — this rule BINDS you" if obs.get("held")
                 else " — you do not hold this rule; it applies for the rest of this run only")
        return (f"OBSERVATION (read_rule {obs['name']}, {obs['lines']} lines{binds}). "
                "It states a principle: apply it to the case in front of you.\n"
                f"{obs['content']}")
    if kind == "memory_write":
        if err := obs.get("error"):
            # edit mode's refusals (no such note, an anchor that does not match — size is
            # never one). The note is untouched. Checked before any success field is read.
            topics = (f" Existing topics: {', '.join(obs['topics']) or '(none yet)'}."
                      if "topics" in obs else "")
            return f"OBSERVATION (memory_write {obs.get('name')}.md NOT written): {err}{topics}"
        if obs.get("deleted"):
            fate = ("deleted and INDEX updated" if obs.get("existed")
                    else "did not exist — nothing to delete")
            return f"OBSERVATION (memory_write): note {obs['name']}.md {fate}."
        # a note past the advised size LANDS (memops): one line, never a refusal to trim against
        over = (f" It is {obs['over_advised']} line(s) over the advised ~100 — when this topic "
                "next changes, split part of it into a new note." if obs.get("over_advised")
                else "")
        if meta := obs.get("meta"):
            # what notemeta RECORDED — an unrenderable value is left out, so naming the kept
            # set is how a run learns one was dropped (D268)
            over += " INDEX line records " + ", ".join(
                f"stale after {meta['stale_after']}" if key == "stale_after"
                else notemeta.verified_mark(meta[key]) for key in notemeta.FIELDS
                if key in meta) + "."
        if obs.get("edited"):
            # edit mode: say where the note now stands, so the next anchor can be chosen
            # without re-reading the whole note
            return (f"OBSERVATION (memory_write {obs['name']}.md, edit mode): replaced "
                    f"{obs['replacements']} occurrence(s); the note is now {obs['lines']} "
                    f"lines.{over}{_SAVED}")
        return (f"OBSERVATION (memory_write): note {obs['name']}.md "
                f"{'created' if obs.get('created') else 'revised'} ({obs['lines']} lines); "
                f"INDEX.md updated from 'about'.{over}{_SAVED}")
    return None
