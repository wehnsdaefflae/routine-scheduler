"""The curated stores a run reads and writes by NAME, not by path — `.memory/` and the rule library.

These look like file actions and are deliberately not: the generic file kinds are REJECTED
inside `.memory/`, so `memory_read`/`memory_write` are the only way in. That is what lets the
engine own `INDEX.md` (built from each write's `about`).

A note's SIZE is advice, not a gate (P3): a refusal only had runs spend turns trimming, or
deleting evidence, to fit. The write lands and its observation says how far over it is.

`read_rule` is here for the same reason — a rule is addressed by slug from the ONE library copy,
never forked into the routine — and is ungated: a routine must be able to read what binds it.
"""

from __future__ import annotations

from rsched.core.ids import is_slug
from rsched.core.paths import atomic_write
from rsched.engine.actions.authoring import anchor_edit
from rsched.engine.files import readwindow
from rsched.engine.loop.run_context import RunContext, work_dir

from . import notegrep, notemeta, notereads, runsearch

#: The ADVISED size of one note — read by the observation's over-size line, never a refusal.
MEMORY_NOTE_ADVISED_LINES = 100


def _memory_topics(mem_dir) -> list[str]:
    if not mem_dir.is_dir():
        return []
    return sorted(p.stem for p in mem_dir.glob("*.md") if p.name != "INDEX.md")

def _memory_index_upsert(mem_dir, name: str, about: str | None,
                         meta: dict | None = None) -> None:
    """INDEX.md is engine-owned: one `- <name>.md: <about>` line per note, updated in the
    same operation as the note itself so the catalog can never drift. about=None removes.

    ONE line is the invariant every later upsert relies on (the replace finds an entry by its
    prefix), so `about` is folded onto a single line — a continuation would be an orphan.

    `meta` is the note's expiry and provenance (D268, engine/memory/notemeta.py), rendered onto the
    SAME line so a note's freshness has no second store to drift.
    """
    index = mem_dir / "INDEX.md"
    lines = index.read_text(encoding="utf-8").splitlines() if index.exists() else []
    prefix = f"- {name}.md:"
    previous = next((ln for ln in lines if ln.startswith(prefix)), "")
    lines = [ln for ln in lines if not ln.startswith(prefix)]
    if about is None and meta and previous:
        # marking an existing note verified without restating its SUBJECT: carry the `about`
        # forward off the line being replaced, markers stripped, so the catalog keeps saying
        # what the note is about
        about = notemeta.about_of(previous)
    if about is not None:
        # MERGE, never replace: a revision that says nothing about expiry keeps the date an
        # earlier run recorded, and a write stating only `verified` leaves it standing
        merged = {**notemeta.meta_of(previous), **(meta or {})}
        lines.append(f"{prefix} {' '.join(about.split())}{notemeta.index_suffix(merged)}")
    atomic_write(index, "\n".join(lines) + ("\n" if lines else ""))

def _note_page(name: str, path, action: dict, **extra) -> dict:
    """One PAGE of a note, under `read_file`'s window semantics: the same `start_line` /
    `start_char` / `max_lines` fields, the same line cap, and a page past the observation's
    char cap END-truncated with the arguments that continue it IN SEQUENCE.

    A note is read to be quoted or SPLIT verbatim, and the only route in is this action — so a
    head+tail elision left the advised-size line asking for a split no run could perform
    (R3980, moltbook-heartbeat: a 343-line note arrived as 8,000 of 28,514 chars, and
    `memory_write`'s edit mode needs an anchor copied exactly from text it never saw). The
    default window is the whole note up to `readwindow.MAX_LINES`, so "returns it whole" stays
    true for every note short of that.
    """
    start = int(action.get("start_line") or 1) or 1
    asked = int(action.get("max_lines") or 0) or readwindow.MAX_LINES
    start_char = max(0, int(action.get("start_char") or 0))
    with path.open(encoding="utf-8", errors="replace") as fh:
        page, total, first = readwindow.window((ln.rstrip("\n") for ln in fh), start, asked)
    if start_char and page:
        page = [page[0][start_char:], *page[1:]]
    out = readwindow.windowed(f"{name}.md", page, total, first, asked, start_char)
    out.pop("path", None)
    return {"kind": "memory_read", "name": name, "lines": len(page), **out, **extra}

def do_memory_read(action: dict, ctx: RunContext) -> dict:
    """One note, the INDEX the digest points at, a search INSIDE one note, or — given `args`
    alone — a search of the routine's past runs (engine/memory/runsearch.py). A note read from the
    routine's own notebook is counted (engine/memory/notereads.py). A note is PAGED like a file read
    (`_note_page`).

    The three addressings are what the two fields MEAN together: `name` alone is the note,
    `args` alone searches the runs, and both is "find these words in this note"
    (engine/memory/notegrep.py) — the shape runs reached for most often while it was refused, and
    the one that keeps the paging fields usable on a note too long to read whole.

    The index is served here (under the names the digest's pointer prints,
    `notemeta.is_index_name`) because `read_file` refuses every `.memory/` path. Writing it
    stays refused: the engine owns the file.
    """
    terms = " ".join(map(str, action["args"])) if action.get("args") else ""
    if terms and not action.get("name"):   # a SEARCH of the past runs instead of a note
        return runsearch.search(ctx.routine.dir, ctx.run_ts, terms)
    # past that branch a `name` is present: the grammar refuses a read addressing neither
    # store (notemeta.read_problems), so every route below has a note to read or search
    name = str(action["name"])
    mem_dir = work_dir(ctx) / ".memory"
    if notemeta.is_index_name(name):
        index = mem_dir / "INDEX.md"
        if not index.is_file():
            return {"kind": "memory_read", "name": name, "missing": True,
                    "topics": _memory_topics(mem_dir)}
        return (notegrep.find(name, index, terms) if terms
                else _note_page(name, index, action, index=True))
    path = mem_dir / f"{name}.md"
    if not path.is_file():
        return {"kind": "memory_read", "name": name, "missing": True,
                "topics": _memory_topics(mem_dir)}
    notereads.noted(ctx, mem_dir, name)
    # a search inside the note is a read OF that note: counted the same way, since what it
    # measures is whether the notebook was consulted
    return notegrep.find(name, path, terms) if terms else _note_page(name, path, action)

def do_read_rule(action: dict, ctx: RunContext) -> dict:
    """Read a general RULE from the shared library — the only way a run sees rule prose.

    Rules live in ONE place and are read-only to every run: this action never writes, and the
    held set is routine.yaml config the user owns. The prose is deliberately NOT in the
    composed prompt — the digest names each held rule beside when it applies; the run
    fetches the one it needs, so an unread rule costs nothing every turn. `name: "list"`
    returns the catalog (mirroring `util name=list`), which is how a run reaches a rule it
    does not hold: it applies for this run only, and asking the user to make it permanent is
    a finish-summary or deferred-ask_user matter.
    """
    from rsched.library import library_docs

    name = action["name"]
    home = ctx.server.rules_home
    # "held" = bound by this routine's own config, so the model can tell a rule it should
    # ALREADY be applying from one it is consulting for the first time.
    held = set(ctx.routine.rules)
    if name == "list":
        return {"kind": "read_rule", "name": "list",
                "rules": [{"slug": d["slug"], "summary": d["summary"],
                           "held": d["slug"] in held} for d in library_docs.list_docs(home)]}
    # A rule is addressed by its SLUG, never by a path: `read_doc` joins the name onto the
    # library dir, so a `../` or absolute name would read any .md past the run's fs jail.
    # validate_action refuses such a name first; this is the backstop.
    raw = library_docs.read_doc(home, name) if is_slug(name) else None
    if raw is None:
        return {"kind": "read_rule", "name": name, "missing": True,
                "available": library_docs.slugs(home)}
    body = library_docs.doc_body(raw).strip()
    return {"kind": "read_rule", "name": name, "content": body,
            "lines": len(body.splitlines()), "held": name in held}

def do_memory_write(action: dict, ctx: RunContext) -> dict:
    name = action["name"]
    mem_dir = work_dir(ctx) / ".memory"
    path = mem_dir / f"{name}.md"
    if action.get("delete"):
        existed = path.is_file()
        if existed:
            path.unlink()
            _memory_index_upsert(mem_dir, name, None)
        return {"kind": "memory_write", "name": name, "deleted": True, "existed": existed}
    mem_dir.mkdir(exist_ok=True)
    created = not path.exists()
    replacements = 0
    if action.get("anchor") is not None:
        # EDIT MODE, through authoring's one anchor rule: the note is patched engine-side, so
        # a small addition never re-emits (and risks losing) the whole note.
        if created:
            return {"kind": "memory_write", "name": name, "error":
                    f"no note {name!r} exists to edit — pass 'content' (the whole note) and "
                    "'about' to create one", "topics": _memory_topics(mem_dir)}
        before = path.read_text(encoding="utf-8")
        patched, problem = anchor_edit(
            before, action, current="the note",
            verbatim_from=f'{{"kind": "memory_read", "name": "{name}"}}',
            whole="'content' (the whole note)")
        if problem:
            return {"kind": "memory_write", "name": name, "error": problem}
        replacements = before.count(str(action["anchor"]))
        data = patched.rstrip() + "\n"
    else:
        data = str(action["content"]).rstrip() + "\n"
    atomic_write(path, data)
    meta = notemeta.from_action(action)
    if action.get("about") is not None or not action.get("anchor") or meta:
        # an edit does not change the note's SUBJECT, so `about` is optional there; a revised
        # one still updates the engine-owned INDEX line — and so does metadata alone (D268),
        # which is how a run marks an unchanged note verified
        about = action.get("about")
        _memory_index_upsert(mem_dir, name, None if about is None else str(about), meta)
    lines = len(data.splitlines())
    out = {"kind": "memory_write", "name": name, "created": created, "lines": lines}
    if meta:
        # named in the observation because what notemeta could not render was LEFT OUT: a run
        # that sent `stale_after: "soon"` sees that nothing was recorded (notemeta's docstring)
        out["meta"] = meta
    if lines > MEMORY_NOTE_ADVISED_LINES:
        out["over_advised"] = lines - MEMORY_NOTE_ADVISED_LINES
    if action.get("anchor") is not None:
        out.update(edited=True, replacements=replacements)
    return out
