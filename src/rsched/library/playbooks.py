"""PLAYBOOKS on disk: saved, generalized conversation briefs that seed a new conversation.

Each is a folder `<library>/playbooks/<slug>/` with an always-loaded `MAIN.md` (front matter,
then parameters and instructions) and optional detail files read on demand. A playbook is a
template, never executed. The catalog is derived from the front matter; there is no index. This
module only stores: the caller lints before a write and commits `playbooks/<slug>` after it.

The catalog is ordered MARKED FIRST (`bookmarked` in the front matter), then by slug, so the
one a person reaches for weekly is at the top of every reader of it instead of being found by
reading the whole library each time.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import yaml

from rsched.core.frontmatter import parse_lenient
from rsched.core.ids import is_slug
from rsched.core.paths import atomic_write

MAIN = "MAIN.md"
#: The front-matter keys, in the order MAIN.md writes them. `when` is the one-line catalog entry,
#: `axis` names what varies between uses, and `bookmarked` is the person's own mark on the
#: playbook — stored here rather than in a browser, so it survives a different browser and a
#: restart (`set_bookmark` is its one writer).
FRONT_KEYS = ("slug", "title", "when", "tags", "axis", "bookmarked", "updated")

#: The front-matter key the mark lives under.
BOOKMARK = "bookmarked"


def playbooks_dir(home: Path) -> Path:
    """The playbooks/ subdir of the library repo root."""
    return home / "playbooks"


def _playbook_dir(home: Path, slug: str) -> Path | None:
    """`<library>/playbooks/<slug>`, or None when `slug` is not a slug.

    The ONE gate between a caller's slug and the filesystem: web routes pass the URL segment
    straight through, and `playbooks/..` is the library root, which a delete would take whole.
    """
    return playbooks_dir(home) / slug if is_slug(slug) else None


def _safe_detail_name(name: str) -> str:
    """A traversal-proof `<kebab>.md` detail filename."""
    stem = re.sub(r"[^a-z0-9-]+", "-", str(name).lower().removesuffix(".md")).strip("-") or "detail"
    return f"{stem}.md"


def list_playbooks(home: Path) -> list[dict]:
    """One entry per playbook, by slug. `summary` and `when` are the same line under both keys:
    the Library tab's generic renderer reads one and the picker the other.
    """
    d = playbooks_dir(home)
    if not d.is_dir():
        return []
    out: list[dict] = []
    # a folder whose name is no slug cannot be opened by one, so the catalog omits it
    for sub in sorted(p for p in d.iterdir() if p.is_dir() and is_slug(p.name)):
        main = sub / MAIN
        if not main.is_file():
            continue
        meta, _ = parse_lenient(main.read_text(encoding="utf-8"))
        when = str(meta.get("when") or "").strip()
        details = sorted(p.name for p in sub.glob("*.md") if p.name != MAIN)
        out.append({"slug": sub.name,
                    "title": str(meta.get("title") or sub.name),
                    "summary": when,
                    "when": when,
                    "axis": str(meta.get("axis") or "").strip(),
                    "bookmarked": bool(meta.get(BOOKMARK)),
                    "tags": meta.get("tags") or [],
                    "updated": str(meta.get("updated") or ""),
                    # as the document wrote it: `playbook_setup.proposal` is what sanitizes it
                    "setup": meta.get("setup") if isinstance(meta.get("setup"), dict) else {},
                    "details": details})
    # The MARKED ones first, each group by slug as before: the order is the catalog's, so every
    # reader of it — the picker, the Library tab, an agent — agrees without sorting again.
    out.sort(key=lambda p: (not p["bookmarked"], p["slug"]))
    return out


def slugs(home: Path) -> list[str]:
    """The slugs `list_playbooks` lists."""
    return [p["slug"] for p in list_playbooks(home)]


def read_playbook(home: Path, slug: str) -> dict | None:
    """`{slug, content (whole MAIN.md), body (without front matter), meta, details: {name: text}}`,
    or None when there is no such playbook.
    """
    sub = _playbook_dir(home, slug)
    if sub is None or not (sub / MAIN).is_file():
        return None
    text = (sub / MAIN).read_text(encoding="utf-8")
    meta, body = parse_lenient(text)
    details = {p.name: p.read_text(encoding="utf-8")
               for p in sorted(sub.glob("*.md")) if p.name != MAIN}
    return {"slug": slug, "content": text, "body": body.strip(), "meta": meta, "details": details}


def read_detail(home: Path, slug: str, name: str) -> str | None:
    """One detail file's text (bare filename only — no path traversal)."""
    sub = _playbook_dir(home, slug)
    if sub is None or "/" in name or ".." in name:
        return None
    p = sub / name
    return p.read_text(encoding="utf-8") if p.is_file() and p.suffix == ".md" else None


def compose_main(meta: dict, body: str) -> str:
    """A MAIN.md: the canonical front-matter keys in order, any others after them, empty values
    dropped, then the body.
    """
    ordered = {k: meta[k] for k in FRONT_KEYS if str(meta.get(k) or "").strip() or meta.get(k) == 0}
    for k, v in meta.items():
        if k not in ordered and v not in (None, ""):
            ordered[k] = v
    fm = yaml.safe_dump(ordered, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm}\n---\n\n{body.strip()}\n"


def _keeping_the_mark(main_path: Path, text: str) -> str:
    """`text`, with the mark the stored MAIN.md already carried put back — unless `text` states
    the key itself, which is then the newer word on it.

    THE REASON THIS IS NOT THE CALLER'S JOB: a distillation and a hand edit both compose MAIN.md
    WHOLE from what they know (`authoring/playbook_distill.materialize`,
    `web/library/playbooks.put_playbook`), and neither knows about a mark. Without this, marking
    a playbook and then revising it from a conversation would silently unmark it — the person's
    own state lost to a write about something else. The mark is the STORE's, so the store keeps
    it.
    """
    if not main_path.is_file():
        return text
    new_meta, _ = parse_lenient(text)
    if BOOKMARK in new_meta:
        return text
    old_meta, _ = parse_lenient(main_path.read_text(encoding="utf-8"))
    if not old_meta.get(BOOKMARK):
        return text
    meta, body = parse_lenient(text)
    return compose_main({**meta, BOOKMARK: True}, body)


def set_bookmark(home: Path, slug: str, *, marked: bool) -> bool:
    """Mark or unmark one playbook, in its own MAIN.md; False when there is no such playbook.

    The one writer of the mark. An unmarked playbook carries no key at all rather than `false`,
    so nothing about it changes for a person who never marks anything.
    """
    pb = read_playbook(home, slug)
    if pb is None:
        return False
    meta = dict(pb["meta"])
    if marked:
        meta[BOOKMARK] = True
    else:
        meta.pop(BOOKMARK, None)
    sub = _playbook_dir(home, slug)
    if sub is None:                 # it went away between the read and the write
        return False
    atomic_write(sub / MAIN, compose_main(meta, pb["body"]))
    return True


def write_playbook(home: Path, slug: str, *,
                   main: str, details: dict[str, str] | None = None) -> None:
    """Write MAIN.md (its full text) and, when `details` is given, make the detail files exactly
    those: one not named is removed, so a revision drops stale ones. None leaves them alone.
    Raises ValueError for a `slug` that is not one.
    """
    sub = _playbook_dir(home, slug)
    if sub is None:
        raise ValueError(f"not a playbook slug: {slug!r}")
    sub.mkdir(parents=True, exist_ok=True)
    atomic_write(sub / MAIN, _keeping_the_mark(sub / MAIN, main).rstrip() + "\n")
    if details is None:
        return
    keep = {MAIN}
    for name, body in details.items():
        fn = _safe_detail_name(name)
        atomic_write(sub / fn, body.rstrip() + "\n")
        keep.add(fn)
    for p in sub.glob("*.md"):
        if p.name not in keep:
            p.unlink()


def delete_playbook(home: Path, slug: str) -> bool:
    """Remove the whole folder; False when there is none."""
    sub = _playbook_dir(home, slug)
    if sub is None or not sub.is_dir():
        return False
    shutil.rmtree(sub)
    return True


def unique_slug(home: Path, base: str) -> str:
    """`base`, suffixed `-2`, `-3`, … so a Save never clobbers an existing playbook."""
    existing = set(slugs(home))
    if base not in existing:
        return base
    n = 2
    while f"{base}-{n}" in existing:
        n += 1
    return f"{base}-{n}"
