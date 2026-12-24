"""Settings PATTERNS: named, immutable settings documents a routine can follow, judged and read
in the settings vocabulary. The files themselves are `library/patterns.py`'s.

A routine's settings stay its own: `routine.yaml` records every value plus the `pattern:` it
follows. A pattern is a reference to read the routine against and a starting point whose values
are PROPOSED; nothing resolves one at load, so deleting it changes no follower's settings.

    title: Watch and digest
    summary: <one line — what a routine on this pattern does>
    workflow: <the abstract workflow slug it is designed around>
    when: <when to pick it — what the recommender and the creation flow match on>
    asks:            # what creation must settle with the person for a routine on it
      - {field: fs_read_roots, question: Which folders does it read?}
    settings: {<field>: <value>, ...}   # only governed fields; see fields.GOVERNABLE
    created: <iso>
    from_routine: <slug>                # when saved from a routine page
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_yaml
from rsched.library import patterns as files

from . import fields, validate


def problems(doc: dict) -> list[str]:
    """What is wrong with a pattern document, as sentences; empty when it is sound.

    Field names, folder grants and VALUES: `validate` is the judge the pending-changes writer
    uses, so a pattern never carries a value the accept route would refuse — which would cost
    the person their whole accept — nor a credential store, which creation would mount on every
    routine made from it.
    """
    out = [f"{key} is required" for key in ("title", "summary", "workflow")
           if not str(doc.get(key) or "").strip()]
    settings = doc.get("settings")
    if not isinstance(settings, dict) or not settings:
        out.append("settings must name at least one field")
        return out
    for key in settings:
        if key not in fields.BY_KEY:
            out.append(f"settings.{key}: not a setting")
        elif not fields.BY_KEY[key].governable:
            out.append(f"settings.{key}: a pattern never carries a routine's own {key}")
        elif why := validate.problem(key, settings[key]):
            out.append(f"settings.{why}")
    asks = doc.get("asks") or []
    if not isinstance(asks, list):
        return [*out, "asks must be a list"]
    out.extend(f"asks: {ask!r} needs a known field and a question" for ask in asks
               if not (isinstance(ask, dict) and ask.get("field") in fields.BY_KEY
                       and str(ask.get("question") or "").strip()))
    return out


def read(libraries_home: Path, slug: str) -> dict | None:
    """The pattern `slug` with its settings in canonical form and its own `problems`, or None
    when there is none to use.
    """
    doc = files.document(libraries_home, slug)
    return None if doc is None else _row(slug, doc)


def _row(slug: str, doc: dict) -> dict:
    raw, asks = doc.get("settings"), doc.get("asks")
    settings = {k: fields.canonical(k, v) for k, v in raw.items()
                if k in fields.BY_KEY and fields.BY_KEY[k].governable} \
        if isinstance(raw, dict) else {}
    return {"slug": slug, "title": str(doc.get("title") or slug),
            "summary": str(doc.get("summary") or ""), "workflow": str(doc.get("workflow") or ""),
            "when": str(doc.get("when") or ""), "asks": asks if isinstance(asks, list) else [],
            "settings": settings, "created": str(doc.get("created") or ""),
            "from_routine": str(doc.get("from_routine") or ""),
            "problems": problems(doc)}


def list_all(libraries_home: Path) -> list[dict]:
    """Every usable pattern, in file order."""
    return [_row(slug, doc) for slug, doc in files.documents(libraries_home).items()]


def create(libraries_home: Path, slug: str, doc: dict) -> dict:
    """Write a NEW pattern and return it as `read` gives it. Refuses an existing slug
    (FileExistsError) and an unsound document (ValueError). The caller commits the library.

    The settings are judged as given and again in canonical form: canonicalizing first would
    drop a misspelled field, and the refusal would not name it.
    """
    path = files.path(libraries_home, slug)
    if path.exists():
        raise FileExistsError(f"a pattern named {slug!r} already exists")
    body = {**{key: str(doc.get(key) or "").strip()
               for key in ("title", "summary", "workflow", "when")},
            **({"asks": doc["asks"]} if doc.get("asks") else {}),
            "settings": doc.get("settings"),
            "created": now_iso(),
            **({"from_routine": doc["from_routine"]} if doc.get("from_routine") else {})}
    _refuse_unsound(body)
    body["settings"] = {k: fields.canonical(k, v) for k, v in body["settings"].items()}
    _refuse_unsound(body)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_yaml(path, body)
    stored = read(libraries_home, slug)
    if stored is None:
        raise OSError(f"the pattern {slug!r} was written but does not read back")
    return stored


def _refuse_unsound(body: dict) -> None:
    if found := problems(body):
        raise ValueError("; ".join(found))
