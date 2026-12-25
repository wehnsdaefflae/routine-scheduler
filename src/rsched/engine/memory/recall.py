"""RECALL — pointing a run at something it already knows, at the moment it is relevant.

Two stores, one scorer: the files a compaction archived from THIS run (`runs/<ts>/history/`), and
the routine's own `.memory/` notes. When what the run is doing overlaps an entry, the observation
tail names it: one entry per store, above a floor score, never twice in a run, with a cooldown.
Token overlap is deterministic and cheap; a wrong pointer teaches the run to ignore the layer,
so it is a pointer and never a fetch. Whether one is followed is counted in `notereads`.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.engine.actions.actionbrief import canon
from rsched.engine.loop.historyarchive import parse_index
from rsched.engine.loop.run_context import work_dir

from . import index, notereads

#: Tokens too common in an action string or an index line to carry any signal.
_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "from", "at", "by",
    "is", "it", "this", "that", "what", "when", "read", "file", "files", "run", "turn", "md",
    "state", "util", "write", "json", "py", "self", "new", "get", "set", "how", "was", "were",
})
_MIN_TOKEN = 3

#: The floor a match must clear to be worth a line: below it the top hit is mostly noise.
_MIN_SCORE = 3.0
#: A filename stem is a topic somebody CHOSE, so a hit there outweighs one in the description.
_NAME_WEIGHT = 3.0
#: Turns between two pointers into one store: a run working one topic is told once.
_COOLDOWN = 8

#: The turn prefix an archived file's name carries.
_TURN_PREFIX = re.compile(r"^t(\d+)-")


def configure(loop) -> None:
    """This layer's run state: the entries already named and the cooldown, per store — an
    archived file says nothing about a note, so one's pointer must not silence the other's.
    """
    loop._recalled = set()
    loop._recall_after = 0
    loop._memrecalled = set()
    loop._memrecall_after = 0


def _tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", str(text).lower())
            if len(t) >= _MIN_TOKEN and t not in _STOPWORDS}


def _subject(action: dict, obs: dict) -> set[str]:
    """What the run is doing THIS turn, as scoring tokens."""
    return (_tokens(canon(action)) | _tokens(action.get("say", ""))
            | _tokens(obs.get("kind", "")))


def _score(entry: tuple[str, str], subject: set[str]) -> float:
    name, about = entry
    stem = _TURN_PREFIX.sub("", name[:-3])
    return (_NAME_WEIGHT * len(_tokens(stem) & subject)) + len(_tokens(about) & subject)


def best_match(entries: list[tuple[str, str]], subject: set[str],
               seen: set[str]) -> tuple[str, str] | None:
    """The one `(file name, about)` entry most worth naming for this subject, or None."""
    ranked = [(_score(e, subject), e) for e in entries if e[0] not in seen]
    if not ranked:
        return None
    score, entry = max(ranked, key=lambda pair: pair[0])
    return entry if score >= _MIN_SCORE else None


def index_entries(hist_dir: Path) -> list[tuple[str, str]]:
    """(file name, about) for every line of the archive's engine-written INDEX.md."""
    try:
        text = (hist_dir / "INDEX.md").read_text(encoding="utf-8")
    except OSError:
        return []
    return list(parse_index(text).items())


def memory_entries(mem_dir: Path) -> list[tuple[str, str]]:
    """(file name, about) for every line of `.memory/INDEX.md`. A STALE note is left out: the
    digest tells the run not to trust it, so a pointer at one would contradict it.
    """
    try:
        lines = (mem_dir / index.FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    fresh, _stale = index.partition_stale([ln for ln in lines if ln.startswith("- ")])
    out: list[tuple[str, str]] = []
    for line in fresh:
        name = line[2:].split(":", 1)[0].strip()
        if name.endswith(".md") and not index.is_index_name(name):
            out.append((name, index.about_of(line)))
    return out


def at_memory(loop, action: dict, obs: dict) -> str:
    """The tail naming a NOTE whose subject overlaps what the run just did — "" for nothing.
    Live from the run's first turn: the notebook needs no compaction to exist.
    """
    if loop.ctx.turn < loop._memrecall_after:
        return ""
    match = best_match(memory_entries(work_dir(loop.ctx) / ".memory"), _subject(action, obs),
                       loop._memrecalled)
    if match is None:
        return ""
    name, about = match
    loop._memrecalled.add(name)
    loop._memrecall_after = loop.ctx.turn + _COOLDOWN
    topic = name[:-3]
    notereads.mark_pointed(loop.ctx, topic)
    return (f"\n[MEMORY: you have a note on this — `{topic}`: {about} "
            f"Read it with memory_read name={topic} rather than re-discovering it.]")


def at_observation(loop, action: dict, obs: dict) -> str:
    """The tail naming an ARCHIVED file worth reading — "" for nothing, and before the run's
    first compaction.
    """
    if not loop._history_active or loop.ctx.turn < loop._recall_after:
        return ""
    match = best_match(index_entries(loop.ctx.run_dir / "history"), _subject(action, obs),
                       loop._recalled)
    if match is None:
        return ""
    name, about = match
    loop._recalled.add(name)
    loop._recall_after = loop.ctx.turn + _COOLDOWN
    turn = _TURN_PREFIX.match(name)
    where = f" (archived at turn {turn.group(1)})" if turn else ""
    return (f"\n[HISTORY: you archived this{where} — `{loop._hist_rel}/{name}`: {about}. "
            "read_file it if you need the detail; the live context no longer has it.]")
