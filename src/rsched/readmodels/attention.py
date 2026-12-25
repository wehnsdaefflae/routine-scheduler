"""What one run produced that might need the operator, sorted into seven classes.

Four classes are DERIVED from what the engine records; the other three no record shows, so only
there may the run itself MARK something (`finishfields.MARKED`). A mark in a derived class is
dropped: it would be the run's opinion of its own work, where a recorded fact exists.
Every row carries its content inline (`text`, `detail`), never just an id to look up.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from rsched.core import memo
from rsched.core.paths import read_json
from rsched.engine.actions.finishfields import MARKED
from rsched.health.stream import health_records, stream_path

#: The classes in the order the operator set, which is the order rows are served in. `source`
#: names where a row comes from, so a label can be checked.
CLASSES: tuple[dict, ...] = (
    {"id": "a", "label": "context for something to decide",
     "source": "questions/pending (an ask this run filed, with its options)"},
    {"id": "b", "label": "an unexpected event",
     "source": "health.vocab.EVENTS via .control/health-events.jsonl"},
    {"id": "c", "label": "outgoing or incoming communication",
     "source": "marked by the run — no stream records that a message went out"},
    {"id": "d", "label": "a reached goal",
     "source": "status.json goals[] with status=met, and its evidence"},
    {"id": "e", "label": "a block the system cannot resolve itself",
     "source": "a partial finish (its own contract), and a blocking ask"},
    {"id": "f", "label": "a methodological or strategic pivot",
     "source": "marked by the run — nothing records one"},
    {"id": "g", "label": "a confirmed dead-end",
     "source": "marked by the run — nothing records one"},
)

#: The classes the engine's own records answer.
DERIVED = tuple(c["id"] for c in CLASSES if c["id"] not in MARKED)

_ORDER = {c["id"]: i for i, c in enumerate(CLASSES)}

#: `q-<run ts>-<turn>`: an ask's id names the run that filed it.
_QID = re.compile(r"^q-(\d{8}-\d{6})-\d+$")

_TEXT_CAP = 300
_DETAIL_CAP = 400


def attention_for_runs(home: str | Path, run_dirs: Sequence[str | Path]) -> dict[str, list[dict]]:
    """`{run dir: its rows}`, a key for every dir asked for. The health stream is read once for
    all of them, and the answer is kept until one of the files it was read from changes.
    """
    dirs = [Path(d) for d in run_dirs]
    key = "attention:" + "|".join(sorted(str(d) for d in dirs))
    sources = [stream_path(Path(home)), *(path for d in dirs for path in _sources(d))]
    return memo.memoized(key, sources, lambda: _fold(Path(home), dirs))


def classify_run(run_dir: Path, events: Sequence[dict] = ()) -> list[dict]:
    """One run's rows in class order; `events` are the health rows this run filed. A missing or
    unreadable status reads as nothing to report, never as an error.
    """
    status = _status(run_dir)
    if not status:
        return []
    rows = (_goals(status) + _partial(status, run_dir) + _asks(run_dir) + _marked(status)
            + _events(events))
    return sorted(rows, key=lambda r: (_ORDER[r["class"]], r["id"]))


def _pending_dir(run_dir: Path) -> Path:
    return run_dir.parent.parent / "questions" / "pending"


def _sources(run_dir: Path) -> list[Path]:
    """What `classify_run` reads for one run. The pending directory stands for its files: an ask
    is written and settled by rename, which moves the directory's own stamp.
    """
    return [run_dir / "status.json", run_dir / "result.md", _pending_dir(run_dir)]


def _fold(home: Path, dirs: list[Path]) -> dict[str, list[dict]]:
    by_run: dict[str, list[dict]] = {}
    for rec in health_records(home):
        if rec.get("run_id") and rec.get("event"):
            by_run.setdefault(str(rec["run_id"]), []).append(rec)
    return {str(d): classify_run(d, by_run.get(str(_status(d).get("run_id") or ""), []))
            for d in dirs}


def _status(run_dir: Path) -> dict:
    status = read_json(run_dir / "status.json", {})
    return status if isinstance(status, dict) else {}


def _row(cls: str, rid: str, text: str, detail: str = "") -> dict:
    return {"class": cls, "id": rid, "text": str(text)[:_TEXT_CAP],
            "detail": str(detail)[:_DETAIL_CAP].strip()}


def _goals(status: dict) -> list[dict]:
    """(d): the goals recorded as met, each with its evidence."""
    return [_row("d", str(g.get("id") or ""), g["text"], g.get("evidence") or "")
            for g in status.get("goals") or []
            if isinstance(g, dict) and g.get("status") == "met" and g.get("text")]


def _partial(status: dict, run_dir: Path) -> list[dict]:
    """(e): a `partial` finish, which by its own contract means something the run could not
    unblock stopped work it could otherwise have done.
    """
    if status.get("outcome") != "partial":
        return []
    try:
        summary = (run_dir / "result.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        summary = ""
    return [_row("e", str(status.get("run_id") or run_dir.name),
                 "the run could not finish what it was asked to do", summary)]


def _asks(run_dir: Path) -> list[dict]:
    """(a): the asks this run filed that nobody has answered, options inline. A blocking one is
    (e) as well, since the run cannot proceed without it.
    """
    out = []
    for path in sorted(_pending_dir(run_dir).glob("*.json")):
        rec = read_json(path, {})
        if not isinstance(rec, dict):
            continue
        qid = str(rec.get("qid") or "")
        asked_by = _QID.match(qid)
        if not asked_by or asked_by.group(1) != run_dir.name or not rec.get("question"):
            continue
        options = [str(o) for o in (rec.get("options") or [])]
        detail = " · ".join(options) if options else str(rec.get("default") or "")
        out.append(_row("a", qid, rec["question"], detail))
        if rec.get("class") == "blocking" or rec.get("blocks_work"):
            out.append(_row("e", qid, f"blocked on an answer: {rec['question']}", detail))
    return out


def _marked(status: dict) -> list[dict]:
    """(c), (f), (g): what the run itself declared at its finish."""
    out = []
    for entry in status.get("attention") or []:
        if not isinstance(entry, dict):
            continue
        cls, text = str(entry.get("class") or ""), entry.get("text")
        if cls in MARKED and text:
            out.append(_row(cls, str(entry.get("id") or cls), text, entry.get("detail") or ""))
    return out


def _events(events: Sequence[dict]) -> list[dict]:
    """(b): one row per kind of event with how often it was filed, so a repeated event cannot
    make the block longer than the summary it leads. The first filing's detail is kept.
    """
    seen: dict[str, dict] = {}
    for rec in events:
        event = str(rec["event"])
        if event in seen:
            seen[event]["occurrences"] += 1
        else:
            seen[event] = {**_row("b", f"{rec['run_id']}:{event}", event,
                                  rec.get("detail") or ""), "occurrences": 1}
    return list(seen.values())
