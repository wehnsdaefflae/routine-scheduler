"""Search this routine's PAST RUNS — `memory_read` with `args` instead of a note `name`.

What a past run saw but nothing carried forward sits in its transcript. Full-text search over an
SQLite FTS5 index with BM25 returns a few hits from DISTINCT runs, the best with its neighbours,
so a search costs a bounded observation and no model call.

The index is `runs/.recall.sqlite`, engine-owned and refreshed at each search: changed transcripts
re-indexed, pruned runs dropped, the searching run left out.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from rsched.engine.actions.actionbrief import brief_value
from rsched.runs.transcript import read_events

#: The index file inside `runs/`.
INDEX_NAME = ".recall.sqlite"

#: Hits returned, each from a different run.
HITS = 3

#: Neighbouring records shown around the best hit, either side.
AROUND = 2

#: Characters indexed per record, and shown per neighbouring record.
DOC_CHARS = 4_000
SHOW_CHARS = 400

#: Newest past runs kept in the index (the routine's own pruning keeps fewer).
MAX_RUNS = 120

_TS = re.compile(r"^\d{8}-\d{6}$")


def _connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=10)
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5("
               "text, run UNINDEXED, turn UNINDEXED, etype UNINDEXED, kind UNINDEXED)")
    db.execute("CREATE TABLE IF NOT EXISTS indexed (run TEXT PRIMARY KEY, size INTEGER, "
               "mtime REAL)")
    return db


def _transcript(run_dir: Path) -> Path | None:
    for name in ("transcript.jsonl", "transcript.jsonl.gz"):
        if (run_dir / name).is_file():
            return run_dir / name
    return None


def _text(ev: dict) -> tuple[str, str]:
    """(kind, searchable text) for one transcript event, or ("", "") when it is not indexed.
    Indexed is what a run SAW and SAID, and what a person wrote; the engine's own notes are
    boilerplate every run shares.
    """
    # render -> its memory renderers -> this module
    from rsched.engine.observations.render import format_observation

    etype, p = ev.get("type"), ev.get("payload")
    if not isinstance(p, dict):
        return "", ""
    if etype == "assistant_action":
        kind = str(p.get("kind") or "")
        extra = str(p.get("summary") or "") if kind == "finish" else brief_value(p)
        return kind, f"{p.get('say') or ''}\n{extra}"
    if etype == "observation":
        return str(p.get("kind") or ""), format_observation(p)
    if etype == "user_injection" and p.get("source") != "engine":
        return "", str(p.get("text") or "")
    if etype in ("question", "answer"):
        return "", json.dumps(p, ensure_ascii=False)
    if etype == "finish":
        return "finish", str(p.get("summary") or "")
    return "", ""


def _refresh(db: sqlite3.Connection, runs_dir: Path, skip: str) -> int:
    """Bring the index up to date with `runs_dir`; return how many runs it covers."""
    present = sorted((d for d in runs_dir.iterdir() if d.is_dir() and _TS.match(d.name)
                      and d.name != skip), key=lambda d: d.name)[-MAX_RUNS:]
    known = {row[0]: (row[1], row[2]) for row in db.execute("SELECT run, size, mtime FROM indexed")}
    keep = {d.name for d in present}
    for gone in set(known) - keep:
        db.execute("DELETE FROM docs WHERE run = ?", (gone,))
        db.execute("DELETE FROM indexed WHERE run = ?", (gone,))
    for run_dir in present:
        path = _transcript(run_dir)
        if path is None:
            continue
        st = path.stat()
        if known.get(run_dir.name) == (st.st_size, st.st_mtime):
            continue
        db.execute("DELETE FROM docs WHERE run = ?", (run_dir.name,))
        events, _ = read_events(path)
        rows = []
        for ev in events:
            kind, text = _text(ev)
            if text.strip():
                rows.append((text[:DOC_CHARS], run_dir.name, ev.get("turn") or 0,
                             ev.get("type"), kind))
        db.executemany("INSERT INTO docs (text, run, turn, etype, kind) VALUES (?,?,?,?,?)",
                       rows)
        db.execute("INSERT OR REPLACE INTO indexed VALUES (?,?,?)",
                   (run_dir.name, st.st_size, st.st_mtime))
    db.commit()
    return len(keep)


def _match(db: sqlite3.Connection, query: str) -> list[tuple]:
    """The best-scoring records for an FTS5 query, best first."""
    sql = ("SELECT rowid, run, turn, etype, kind, snippet(docs, 0, '«', '»', ' … ', 24) "
           "FROM docs WHERE docs MATCH ? ORDER BY bm25(docs) LIMIT 60")
    return db.execute(sql, (query,)).fetchall()


def _any_of(terms: str) -> str:
    """The same words as an OR of quoted tokens: the broadened second try, and what a query
    that is not valid FTS5 syntax falls back to.
    """
    return " OR ".join(f'"{w}"' for w in re.findall(r"\w+", terms))


def search(routine_dir: Path, run_ts: str, terms: str) -> dict:
    """The `memory_read` observation for a search of the routine's past runs. `terms` is an FTS5
    query, so plain words match ALL first; the observation says when it broadened to ANY.
    """
    out: dict = {"kind": "memory_read", "search": terms}
    runs_dir = routine_dir / "runs"
    if not terms.strip():
        return {**out, "error": "a search needs words in `args`"}
    if not runs_dir.is_dir():
        return {**out, "runs": 0, "hits": []}
    try:
        with closing(_connect(runs_dir / INDEX_NAME)) as db:
            out["runs"] = _refresh(db, runs_dir, run_ts)
            broadened = False
            try:
                rows = _match(db, terms)
            except sqlite3.OperationalError:
                rows = []
            if not rows and (fallback := _any_of(terms)):
                rows, broadened = _match(db, fallback), True
            out["broadened"] = broadened
            out["hits"] = _hits(db, rows)
    except sqlite3.Error as exc:
        return {**out, "error": f"the past-run index could not be read: {exc}"}
    return out


def _hits(db: sqlite3.Connection, rows: list[tuple]) -> list[dict]:
    """The best record of each distinct run, up to HITS; only the first with its neighbours."""
    hits: list[dict] = []
    for rowid, run, turn, etype, kind, snippet in rows:
        if any(h["run"] == run for h in hits):
            continue
        hit = {"run": run, "turn": turn, "etype": etype, "kind": kind, "snippet": snippet}
        if not hits:
            near = db.execute(
                "SELECT turn, etype, kind, substr(text, 1, ?) FROM docs WHERE run = ? AND "
                "rowid BETWEEN ? AND ? AND rowid != ? ORDER BY rowid",
                (SHOW_CHARS, run, rowid - AROUND, rowid + AROUND, rowid)).fetchall()
            hit["around"] = [{"turn": t, "etype": e, "kind": k, "text": x} for t, e, k, x in near]
        hits.append(hit)
        if len(hits) >= HITS:
            break
    return hits


def render(obs: dict) -> str:
    """The observation text for a past-run search."""
    terms = obs.get("search")
    if err := obs.get("error"):
        return f"OBSERVATION (memory_read search {terms!r} FAILED): {err}"
    hits = obs.get("hits") or []
    runs = obs.get("runs", 0)
    if not hits:
        return (f"OBSERVATION (memory_read search {terms!r}): no past run of this routine "
                f"matched ({runs} runs searched; this run is not among them). The search is "
                'by word: try other or fewer words, a quoted "exact phrase", or prefix*.')
    how = (" — no run had ALL the words, so these match ANY of them" if obs.get("broadened")
           else "")
    lines = [(f"OBSERVATION (memory_read search {terms!r} over {runs} past runs of this "
             f"routine, best match first{how}):")]
    for n, hit in enumerate(hits, 1):
        what = hit["etype"] + (f" ({hit['kind']})" if hit.get("kind") else "")
        lines.append(f"{n}. run {hit['run']}, turn {hit['turn']}, {what}: {hit['snippet']}")
        for near in hit.get("around") or []:
            body = " ".join(str(near["text"]).split())
            lines.append(f"   · turn {near['turn']} {near['etype']}: {body}")
    lines.append("A past run's whole record is runs/<ts>/ — its result.md first.")
    return "\n".join(lines)
