"""One library GAP — something a routine holds that the library no longer satisfies — as a
question: when two reports ask the same one, what opened it, and the operator's settled answers.

Dismissing a drift card is its only answer, so the answer is kept against the gap's FINGERPRINT
and the watcher (`daemon/watches/library_watch.py`) asks again only when that differs. An answer
lives exactly as long as its gap: once the gap closes it is forgotten, and the same gap
opening later is a new question.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json

#: The settled answers, relative to the routines home. A missing file means none yet.
STORE = Path(".control") / "library-drift-settled.json"


def fingerprint(routine: str, node: dict) -> str:
    """The identity of one gap: the routine, the entity, its state and the stated reason —
    `absent` and `denied` have different answers, and a reason that widened is a claim the
    operator never read. The library HEAD and the time stay out, since they move on every commit.

    Readable rather than a digest: it is a key in a file the operator may open.
    """
    return "|".join((routine, str(node.get("id") or ""), str(node.get("state") or ""),
                     str(node.get("why") or "")))


def of_record(rec: dict) -> str:
    """The fingerprint of a drift record on disk: the one its writer filed, or, for a record
    that carries only the resolved node, the one derived from it.
    """
    fields = rec.get("fields") or {}
    if stored := str(fields.get("gap") or ""):
        return stored
    node = fields.get("node")
    return fingerprint(str(rec.get("routine") or ""), node if isinstance(node, dict) else {})


def describe(node: dict) -> str:
    """The library things this gap is about, in words — "the zulip util", "the status-page doc" —
    read off the node's machine-readable `source`, never out of its prose. Empty when it names
    none.
    """
    src = node.get("source") or {}
    names = [f"the {name} util" for name in (src.get("utils") or [])]
    if doc := str(src.get("doc") or ""):
        names.append(f"the {doc} doc")
    return " and ".join(names)


def source_paths(node: dict) -> list[str]:
    """The library paths this gap is about, as a pathspec for "did this change touch it?". A doc
    slug does not say whether it is a permission or a rule, so both are named; a path matching
    nothing is harmless.
    """
    src = node.get("source") or {}
    paths = [f"utils/{name}" for name in (src.get("utils") or [])]
    if doc := str(src.get("doc") or ""):
        paths += [f"permissions/{doc}.md", f"rules/{doc}.md"]
    return paths


def trigger(head: str, node: dict, commits: list[tuple[str, str]]) -> str:
    """What OPENED this gap, in the one line the operator reads on the card.

    `commits` are the ones in the change that touched the gap's own files, newest first. One
    commit is the trigger; several name the latest and pick no culprit; none says that what
    opened the gap is not known. `head` is only where it was noticed and never posed as a cause.
    """
    what = describe(node)
    if not commits:
        if not what:
            return (f"Found at library {head[:8]}; this gap names no library file, so what "
                    "opened it is not known from the library's history")
        return (f"Found at library {head[:8]}; nothing in that change touched {what}, so the "
                "commit that opened this gap is not known")
    sha, subject = commits[0]
    if len(commits) == 1:
        return f"Opened by {sha[:8]} ({subject}), which changed {what}"
    return (f"Opened by one of {len(commits)} commits that changed {what}, latest "
            f"{sha[:8]} ({subject})")


def reask_reason(settled: dict[str, dict], routine: str, node: dict) -> str:
    """Why this gap is asked AGAIN: what moved since the answer that does not cover it. Empty for
    a gap that answer does cover, and for a first ask.

    Compared on the fingerprint's own parts, so no second copy can drift from the identity.
    """
    if fingerprint(routine, node) in settled:
        return ""
    nid = str(node.get("id") or "")
    state, why = str(node.get("state") or ""), str(node.get("why") or "")
    for key in sorted(settled):
        parts = key.split("|", 3)       # a reason may itself hold a pipe
        if len(parts) != 4 or parts[0] != routine or parts[1] != nid:
            continue
        was_state, was_why = parts[2], parts[3]
        if was_state != state:
            return (f"You answered this when it read {was_state}; it now reads {state}, which is "
                    "a different question")
        if was_why != why:
            return (f"You answered this when the stated reason was {was_why!r}; it is now "
                    f"{why!r}")
    return ""


def _path(routines_home: Path) -> Path:
    return routines_home / STORE


def load(routines_home: Path) -> dict[str, dict]:
    """Every settled answer, by fingerprint. Unreadable reads as empty: this store must never
    fail a scheduler tick.
    """
    raw = read_json(_path(routines_home))
    settled = raw.get("settled") if isinstance(raw, dict) else None
    if not isinstance(settled, dict):
        return {}
    return {str(k): v for k, v in settled.items() if isinstance(v, dict)}


def settle(routines_home: Path, rec: dict, reason: str = "") -> str:
    """Record that the operator answered the gap this record is about; returns the fingerprint.
    `routine` is kept beside the answer so a closed gap can retire it, and `head` says which
    notice was read.
    """
    key = of_record(rec)
    fields = rec.get("fields") or {}
    settled = load(routines_home)
    settled[key] = {"routine": str(rec.get("routine") or ""),
                    "entity": str(fields.get("entity") or ""),
                    "head": str(fields.get("head") or ""),
                    "reason": reason, "at": now_iso()}
    atomic_write_json(_path(routines_home), {"settled": settled})
    return key


def forget(routines_home: Path, keys: list[str]) -> list[str]:
    """Drop these answers, whose gaps are closed. Returns the keys actually removed."""
    settled = load(routines_home)
    gone = [k for k in keys if settled.pop(k, None) is not None]
    if gone:
        atomic_write_json(_path(routines_home), {"settled": settled})
    return gone
