"""RECALL — bringing something the run already knows back at the moment it is relevant.

TWO STORES, one scorer. Compaction archives the elided middle to `runs/<ts>/history/`
(navigable files + INDEX.md), but a run has to remember the archive exists; and a routine's
`.memory/` notes sit in the digest as INDEX lines whether anyone consults them or not — measured
across the fleet, 26% of runs in routines with five or more notes read NO note at all, which is
the drift D260 answers. So when what the run is doing overlaps an archived topic OR a note's
stated subject, the observation tail says so.

Not a rule ASSIST: this payload is COMPUTED (which file, from which turn or notebook, matched
against what the run just did).

Deterministic token overlap works while a store is small and degrades as it grows. Hence each
store surfaces ONE entry, only above a floor score — a wrong pointer teaches the run to ignore
the layer — and it is a pointer, never a fetch. Embeddings are deliberately not used (a
dependency this framework otherwise avoids) until the cheap path proves insufficient.

The two stores differ in three ways that matter, which is why they are separate functions over
shared scoring rather than one list:

* **Lifetime.** The archive exists only after a compaction in THIS run; the notebook is there
  from turn one, so the memory pointer has no `_history_active` precondition.
* **Index shape.** The history index is engine-written as ``- `name.md` — about``; the memory
  INDEX is `- name.md: about` with freshness markers rendered onto the same line
  (`engine/memory/notemeta.py`), so its `about` is read through `notemeta.about_of` and a note past
  its `stale_after` is never pointed at — a pointer at a note the digest already files as stale
  would send the run to read something it has been told not to trust.
* **What a hit is worth.** A note is a durable, curated claim and the archive is this run's own
  transcript, so the memory pointer costs the run nothing it did not already carry: the note is
  one `memory_read` away and its INDEX line is already in the prompt.

Whether a pointer is FOLLOWED is measured, because the design says to measure before widening
this: `engine/memory/notereads.py` counts a pointed-at note that the run then read, in its own
engine-owned sidecar.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.engine.loop.historyarchive import parse_index
from rsched.engine.loop.run_context import work_dir

from . import notereads

#: Tokens too common in an action string or an index line to carry any signal.
_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "from", "at", "by",
    "is", "it", "this", "that", "what", "when", "read", "file", "files", "run", "turn", "md",
    "state", "util", "write", "json", "py", "self", "new", "get", "set", "how", "was", "were",
})
_MIN_TOKEN = 3

#: The floor a match must clear to be worth a line: below it the top hit is mostly noise.
_MIN_SCORE = 3.0
#: The filename stem is a topic the archival model CHOSE, so a hit there is worth more than one
#: in the body of its description.
_NAME_WEIGHT = 3.0
#: Turns between pointers. The archive does not change within a run except at a compaction, so
#: a run working one topic should be told once, not on every observation.
_COOLDOWN = 8


def configure(loop) -> None:
    """This layer's run state: which entries have been named, per store, and each cooldown.

    The two stores keep SEPARATE sets and cooldowns: pointing at an archived file says nothing
    about a note, so one store's pointer must not silence the other's for eight turns.
    """
    loop._recalled = set()
    loop._recall_after = 0
    loop._memrecalled = set()
    loop._memrecall_after = 0


def _tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", str(text).lower())
            if len(t) >= _MIN_TOKEN and t not in _STOPWORDS}


def index_entries(hist_dir: Path) -> list[tuple[str, str]]:
    """(filename, description) for every line of an engine-written INDEX.md.

    Only parses the shape the engine writes, via the same `historyarchive.parse_index` that carries
    entries forward — the index being engine-owned is what makes its filenames trustworthy.
    """
    try:
        text = (Path(hist_dir) / "INDEX.md").read_text(encoding="utf-8")
    except OSError:
        return []
    return list(parse_index(text).items())


def _score(entry: tuple[str, str], subject: set[str]) -> float:
    name, about = entry
    stem = name[:-3]
    stem = stem.split("-", 1)[1] if re.match(r"^t\d+-", stem) else stem
    return (_NAME_WEIGHT * len(_tokens(stem) & subject)) + len(_tokens(about) & subject)


def best_match(entries: list[tuple[str, str]], subject: set[str],
               seen: set[str]) -> tuple[str, str] | None:
    """The one archived file most worth naming for this subject, or None."""
    ranked = [(_score(e, subject), e) for e in entries if e[0] not in seen]
    if not ranked:
        return None
    score, entry = max(ranked, key=lambda pair: pair[0])
    return entry if score >= _MIN_SCORE else None


def memory_entries(mem_dir: Path) -> list[tuple[str, str]]:
    """(note name, about) for every line of the routine's engine-owned `.memory/INDEX.md`.

    A note the index files as STALE is left out: `notemeta.partition_stale` is what the digest
    uses to stop presenting one as current, and pointing a run at a note it has been told not to
    trust would spend the layer's credibility on the worst possible hit. The `about` comes back
    through `notemeta.about_of`, so the freshness markers rendered onto the line do not become
    scoring tokens.
    """
    from . import notemeta

    try:
        lines = (Path(mem_dir) / "INDEX.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    fresh, _stale = notemeta.partition_stale([ln for ln in lines if ln.startswith("- ")])
    out: list[tuple[str, str]] = []
    for line in fresh:
        name = line[2:].split(":", 1)[0].strip()
        if name.endswith(".md") and not notemeta.is_index_name(name):
            out.append((name, notemeta.about_of(line)))
    return out


def at_memory(loop, action: dict, obs: dict) -> str:
    """The tail naming a NOTE whose subject overlaps what the run just did — "" for nothing.

    The notebook needs no compaction to exist, so unlike the archive pointer this is live from
    the run's first turn. One note, above the same floor, once per cooldown, never twice in a
    run: a second pointer at the same note says nothing the first did not.
    """
    if loop.ctx.turn < getattr(loop, "_memrecall_after", 0):
        return ""
    entries = memory_entries(work_dir(loop.ctx) / ".memory")
    if not entries:
        return ""
    match = best_match(entries, _subject(action, obs), loop._memrecalled)
    if match is None:
        return ""
    name, about = match
    loop._memrecalled.add(name)
    loop._memrecall_after = loop.ctx.turn + _COOLDOWN
    topic = name[:-3]
    notereads.pointed(loop.ctx, topic)
    return (f"\n[MEMORY: you have a note on this — `{topic}`: {about} "
            f"Read it with memory_read name={topic} rather than re-discovering it.]")


def _subject(action: dict, obs: dict) -> set[str]:
    """What the run is doing THIS turn, as scoring tokens — shared by both stores."""
    from rsched.engine.actions.actionschema import canon

    return (_tokens(canon(action)) | _tokens(action.get("say", ""))
            | _tokens(obs.get("kind", "")))


def at_observation(loop, action: dict, obs: dict) -> str:
    """The tail naming an archived file worth reading — "" when nothing is worth naming.

    Costs no turn: it rides the observation the run was getting anyway, and names a file the
    run may or may not choose to open.
    """
    if not loop._history_active or loop.ctx.turn < loop._recall_after:
        return ""
    entries = index_entries(loop.ctx.run_dir / "history")
    if not entries:
        return ""
    match = best_match(entries, _subject(action, obs), loop._recalled)
    if match is None:
        return ""
    name, about = match
    loop._recalled.add(name)
    loop._recall_after = loop.ctx.turn + _COOLDOWN
    turn = re.match(r"^t(\d+)-", name)
    where = f" (archived at turn {turn.group(1)})" if turn else ""
    return (f"\n[HISTORY: you archived this{where} — `{loop._hist_rel}/{name}`: {about}. "
            "read_file it if you need the detail; the live context no longer has it.]")
