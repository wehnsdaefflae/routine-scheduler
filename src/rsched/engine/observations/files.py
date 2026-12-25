"""Observations of the file kinds: `read_file`, `view_image`, `write_file`, `edit_file`.

They say what the content alone does not show: which part of a file was read, that a document was
converted, that an image was not seen, that a written body does not parse.
"""

from __future__ import annotations

from rsched.engine.files import docread, readwindow


def span(f: dict) -> str:
    """`lines 1-200 of 412` (a capped `max_lines` says so) — or, for a directory read,
    `directory listing, entries 1-8 of 8`: the model must know it got a LISTING (which grounds
    a delete of the tree), not a file. A read that entered its first line part-way
    (`start_char`) says where. A CONVERTED document leads with that: the lines are the
    Markdown's and its layout is approximate, which the text itself does not show.
    """
    unit = "directory listing, entries" if f.get("directory") else "lines"
    entered = f", line {f['start_line']} from char {f['start_char']}" if f.get("start_char") else ""
    said = f"{unit} {f['start_line']}-{f['end_line']} of {f['total_lines']}{entered}"
    if asked := f.get("max_lines_capped"):
        said += f"; max_lines {asked} was served as {readwindow.MAX_LINES}, a read's most"
    return f"{docread.clause(f['converted'])}; {said}" if f.get("converted") else said


def read_file(obs: dict) -> str:
    """One file's window, or every part of a batched read — a failed path beside the others."""
    if obs.get("files") is not None:  # batched multi-path read
        parts = []
        for f in obs["files"]:
            if f.get("error"):
                parts.append(f"--- {f['path']} FAILED: {f['error']}")
            else:
                parts.append(f"--- {f['path']} ({span(f)}) ---\n{f['content']}")
        return f"OBSERVATION (read_file, {len(obs['files'])} files):\n" + "\n\n".join(parts)
    if err := obs.get("error"):
        return f"OBSERVATION (read_file {obs.get('path')} FAILED): {err}"
    joint = " — " if obs.get("converted") else ", "
    return f"OBSERVATION (read_file {obs['path']}{joint}{span(obs)}):\n{obs['content']}"


def view_image(obs: dict) -> str:
    """Per image: shown, described by the vision util, or not seen at all."""
    parts = [_image(f, replayed=bool(obs.get("media_replayed"))) for f in obs.get("files", [])]
    if obs.get("media"):
        head = "OBSERVATION (view_image — image(s) attached below for you to see):"
    elif obs.get("media_replayed"):
        head = "OBSERVATION (view_image — image(s) shown to an earlier leg of this run):"
    else:
        head = "OBSERVATION (view_image):"
    return head + "\n" + "\n\n".join(parts)


def _image(f: dict, *, replayed: bool) -> str:
    """One image's line. A failed view reads as a failure and invites nothing."""
    if f.get("error"):
        # downscaling an oversize file is the actionable fact, so it keeps its measurement
        why = f" It was also {f['oversize']}." if f.get("oversize") else ""
        return (f"--- {f['path']} NOT SHOWN — {f['error']}. You have not seen this "
                f"file: describe nothing from it.{why}")
    if f.get("native") and replayed:
        # a resumed leg's prompt is text only: "look at it now" would point at nothing
        return (f"--- {f['path']} ({f['media_type']}) — was shown to an EARLIER "
                "leg of this run and is NOT in this prompt; view_image it again "
                "if you need to see it.")
    if f.get("native"):
        return f"--- {f['path']} ({f['media_type']}) — shown to you below; look at it now."
    if f.get("via") == "vision-util" and f.get("oversize"):
        return (f"--- {f['path']} (described by the vision util — TOO LARGE to show "
                f"you directly: {f['oversize']}):\n{f.get('text', '')}")
    if f.get("via") == "vision-util":
        return (f"--- {f['path']} (described by the vision util — this run's model "
                f"can't view it directly):\n{f.get('text', '')}")
    return f"--- {f['path']}: (no result)"


def write_file(obs: dict) -> str:
    """What was written and where; an append also shows the resulting size, so an unintended
    overwrite is visible.
    """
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
        return base + (f" (appended; file now {size} bytes{fixed})" if size is not None
                       else f" (appended{fixed})") + warn
    return base + warn


def edit_file(obs: dict) -> str:
    """How many occurrences an edit replaced, or why it replaced none."""
    if err := obs.get("error"):
        return f"OBSERVATION (edit_file {obs.get('path')} FAILED): {err}"
    return (f"OBSERVATION (edit_file): replaced {obs['replacements']} occurrence(s) in "
            f"{obs['path']} (now {obs['bytes']} bytes)")


#: Action kind -> its renderer.
RENDERERS = {"read_file": read_file, "view_image": view_image, "write_file": write_file,
             "edit_file": edit_file}
