"""A routines home with self-audit's ledger in it: the report its rows come from, the changelog, and the
item index over them."""

from __future__ import annotations

import json
from pathlib import Path

from rsched.core import memo
from rsched.items.records import SELF_AUDIT_SLUG
from rsched.readmodels.items import index


def item_home(root: Path) -> Path:
    """The routines home under `root`, holding self-audit's folders and nothing else."""
    home = root / "routines"
    for folder in ("audit", "inbox"):
        (home / SELF_AUDIT_SLUG / folder).mkdir(parents=True, exist_ok=True)
    (home / ".control").mkdir(exist_ok=True)
    memo.reset()
    return home


def row(item_id: str, status: str = "open", **fields: object) -> dict:
    """One finding or decision row of a report."""
    return {"id": item_id, "status": status, "title": f"about {item_id}", "detail": "d", **fields}


def report(*findings: dict, decisions: tuple[dict, ...] = (), **header: object) -> dict:
    """A whole report holding these rows."""
    return {"schema": 1, "run_id": "self-audit:20261204-000000",
            "generated": "2026-12-04T01:00:00+01:00", "since": {"commit": "abc"}, "summary": "",
            "findings": list(findings), "decisions": list(decisions), **header}


def write_changelog(home: Path, *rows: dict) -> None:
    """Append rows to self-audit's changelog; it exists afterwards even with none."""
    with (home / SELF_AUDIT_SLUG / "audit" / "changelog.jsonl").open("a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in rows)


def served(home: Path) -> dict[str, dict]:
    """The item index of the home, by id."""
    return {i["id"]: i for i in index.build(home / SELF_AUDIT_SLUG, home)["items"]}
