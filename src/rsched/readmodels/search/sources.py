"""Which files are searchable, and the prose each one holds: pure functions over the two homes.

Searchable: transcripts (child runs and rotated ones included), results, compaction archives, the
ledger and its archive, memory notes, pending decisions and recipe files. Never config, `state/`,
`inbox/`, artifacts, spilled util output or converted documents: they are bulk or transient, and
where a leaked secret would live — what the index never reads it can never leak.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal

from rsched.config import ServerConfig
from rsched.core.memo import run_tree
from rsched.core.paths import read_json
from rsched.runs.ledger import ARCHIVE_DIR
from rsched.runs.transcript import read_events

#: What a hit is, as the console labels it — extend, never repurpose.
type DocKind = Literal["say", "note", "finish", "question", "answer", "user_message", "decision",
                       "ledger", "memory", "recipe", "instruction", "history", "result"]
type Home = Literal["routine", "conversation"]

#: The one source that yields docs of several kinds; every other source IS one kind.
TRANSCRIPT: Final = "transcript"

#: A long text file becomes several docs, cut at paragraph boundaries: nothing of it is dropped,
#: and a snippet stays near its match.
CHUNK_CHARS = 8_000


@dataclass(frozen=True)
class SourceFile:
    """One indexable file plus the metadata every doc extracted from it inherits."""

    path: Path
    home: Home
    slug: str
    run_ts: str = ""     # "" = a routine-level file (ledger, memory, recipe, …)
    sub: str = ""        # the child run's path ("2" or "2/1"), "" = the run itself
    kind: DocKind | Literal["transcript"] = field(kw_only=True)


@dataclass(frozen=True)
class Doc:
    """One searchable unit of prose extracted from a source file."""

    kind: DocKind
    text: str
    turn: int | None = None
    phase: str = ""
    ts: str = ""         # event timestamp (ISO) or the decision's asked stamp


def iter_sources(server: ServerConfig) -> Iterator[SourceFile]:
    """Every searchable file of the routines and conversations homes, in a stable order. The
    background home is left out: its dirs are deleted on delivery, and their results land in the
    owner conversation's transcript.
    """
    yield from _home_sources("routine", server.routines_home)
    yield from _home_sources("conversation", server.conversations_home)


def _home_sources(home: Home, root: Path) -> Iterator[SourceFile]:
    if not root.is_dir():
        return
    for d in sorted(root.iterdir()):
        if not d.name.startswith(".") and d.is_dir() and (d / "routine.yaml").exists():
            yield from _routine_sources(home, d)


def _md_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.md")) if directory.is_dir() else []


def _routine_sources(home: Home, d: Path) -> Iterator[SourceFile]:
    slug = d.name
    own: tuple[tuple[str, DocKind], ...] = (
        ("LEDGER.md", "ledger"), ("instruction.md", "instruction"), ("main.md", "recipe"))
    for name, kind in own:
        if (d / name).is_file():
            yield SourceFile(d / name, home, slug, kind=kind)
    for p in _md_files(d / "stages"):
        yield SourceFile(p, home, slug, kind="recipe")
    for p in _md_files(d / ARCHIVE_DIR):
        yield SourceFile(p, home, slug, kind="ledger")
    for p in _md_files(d / ".memory"):
        if p.name != "INDEX.md":   # derived from the notes it points at
            yield SourceFile(p, home, slug, kind="memory")
    pending = d / "questions" / "pending"
    if pending.is_dir():
        for p in sorted(pending.glob("*.json")):
            yield SourceFile(p, home, slug, kind="decision")
    runs = d / "runs"
    if runs.is_dir():
        for run_dir in sorted(p for p in runs.iterdir() if p.is_dir()):
            yield from _run_sources(home, slug, run_dir)


def _run_sources(home: Home, slug: str, run_dir: Path) -> Iterator[SourceFile]:
    """One run's files: the transcript of every level of its run tree, its result and its
    compaction archives. While a transcript exists both plain and rotated, the plain one counts:
    rotation writes the archive before it unlinks the original.
    """
    ts = run_dir.name
    for level in run_tree(run_dir):
        sub = "/".join(level.relative_to(run_dir).parts[1::2])   # sub/2/sub/1 → "2/1"
        for name in ("transcript.jsonl", "transcript.jsonl.gz"):
            if (level / name).is_file():
                yield SourceFile(level / name, home, slug, ts, sub, kind=TRANSCRIPT)
                break
    if (run_dir / "result.md").is_file():
        yield SourceFile(run_dir / "result.md", home, slug, ts, kind="result")
    for p in _md_files(run_dir / "history"):
        yield SourceFile(p, home, slug, ts, kind="history")


def extract(src: SourceFile) -> list[Doc]:
    """The docs inside one source file. Never raises on an unreadable or malformed file: it
    yields nothing, and a later change to it is looked at again.
    """
    if src.kind == TRANSCRIPT:
        return transcript_docs(src.path)[0]
    if src.kind == "decision":
        return _decision_docs(src.path)
    try:
        text = src.path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return []
    return [Doc(kind=src.kind, text=chunk) for chunk in _chunks(text)]


def _chunks(text: str) -> list[str]:
    """The text cut at paragraph boundaries into pieces of about `CHUNK_CHARS`."""
    if len(text) <= CHUNK_CHARS:
        return [text] if text else []
    out: list[str] = []
    buf: list[str] = []
    size = 0
    for para in text.split("\n\n"):
        if size + len(para) > CHUNK_CHARS and buf:
            out.append("\n\n".join(buf))
            buf, size = [], 0
        buf.append(para)
        size += len(para) + 2
    if buf:
        out.append("\n\n".join(buf))
    return [c for c in out if c.strip()]


def _decision_docs(path: Path) -> list[Doc]:
    """One doc for a pending decision record: its question, options and default."""
    rec = read_json(path)
    if not isinstance(rec, dict):
        return []
    parts = [str(rec.get("question") or "")]
    parts += [str(o) for o in rec.get("options") or [] if str(o)]
    if rec.get("default"):
        parts.append(f"default: {rec['default']}")
    text = "\n".join(p for p in parts if p).strip()
    return [Doc(kind="decision", text=text, ts=str(rec.get("asked") or ""))] if text else []


def transcript_docs(path: Path, offset: int = 0) -> tuple[list[Doc], int]:
    """The prose of one transcript from byte `offset` on — what the model wrote and what the user
    said — with the offset reached, from which a later call continues (`incremental.py`).

    Never the observations: they carry file contents and tool output wholesale, which is bulk,
    derivative, and where a leaked secret would live.
    """
    events, reached = read_events(path, offset)
    docs: list[Doc] = []
    for ev in events:
        payload = ev.get("payload") or {}
        if not isinstance(payload, dict):
            continue
        turn = ev.get("turn") if isinstance(ev.get("turn"), int) else None
        for kind, value in _prose(ev.get("type"), payload):
            text = str(value or "").strip()
            if text:
                docs.append(Doc(kind, text, turn, str(ev.get("phase") or ""),
                                str(ev.get("ts") or "")))
    return docs, reached


def _prose(event_type: object, payload: dict) -> list[tuple[DocKind, object]]:
    """The payload fields of one event that are prose, each with the kind of doc it makes."""
    match event_type:
        case "assistant_action":
            return [("say", payload.get("say")), ("note", payload.get("note"))]
        case "finish":
            return [("finish", payload.get("summary"))]
        case "question":
            return [("question", payload.get("question"))]
        case "answer":
            return [("answer", payload.get("text"))]
        case "user_injection" if payload.get("source") != "engine":
            return [("user_message", payload.get("text"))]
        case _:
            return []
