"""Identifiers: slugs, tags, run ids, question ids, and the stamps they are built from.

A run id is `<slug>:<YYYYMMDD-HHMMSS>`. Its timestamp half is also the run directory's name and
is always UTC, so directory order is time order whatever zone the host keeps.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_RUN_TS = re.compile(r"^\d{8}-\d{6}$")


def is_slug(s: str) -> bool:
    return bool(_SLUG.match(s))


def slugify(name: str, default: str = "routine") -> str:
    """A name reduced to the slug alphabet; `default` is what an empty result becomes. The ONE
    slug rule, so a name cannot round trip two ways depending on what it names.
    """
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    return s or default


def tag_list(value: object, *, limit: int | None = None) -> list[str]:
    """A model-supplied tag value as distinct tags in order of appearance, at most `limit` —
    the ONE tag rule.

    A string is SPLIT on commas and whitespace, never iterated: a model asked for an array
    sometimes answers a string, and its characters are not tags.
    """
    if isinstance(value, str):
        raw: list[object] = [part for part in re.split(r"[,\s]+", value) if part]
    elif isinstance(value, list | tuple):
        raw = list(value)
    else:
        raw = []
    out: list[str] = []
    for item in raw:
        tag = re.sub(r"[^a-z0-9-]+", "-", str(item).lower()).strip("-")
        if tag and tag not in out:
            out.append(tag)
    return out[:limit] if limit else out


def run_ts(now: datetime | None = None) -> str:
    """A run's timestamp id, ALWAYS in UTC. A run-ts carries no offset, so it is written and
    read in UTC alone; the console converts it to the viewer's zone for display.
    """
    now = now or datetime.now(UTC)
    if now.tzinfo is not None:
        now = now.astimezone(UTC)
    return now.strftime("%Y%m%d-%H%M%S")


def run_id(slug: str, ts: str) -> str:
    return f"{slug}:{ts}"


def parse_run_id(rid: str) -> tuple[str, str]:
    """(slug, ts) of a run id. Raises ValueError on a malformed one."""
    slug, sep, ts = rid.partition(":")
    if not sep or not is_slug(slug) or not _RUN_TS.match(ts):
        raise ValueError(f"malformed run id: {rid!r}")
    return slug, ts


def question_id(ts: str, n: int) -> str:
    """The id of the question a run asked at turn `n`."""
    return f"q-{ts}-{n}"


def batch_id(ts: str, n: int) -> str:
    """The id every decision record filed by ONE `ask_user` action shares — keyed to the turn,
    like the question ids it groups, so a card shows which turn asked it.
    """
    return f"qb-{ts}-{n}"


def background_task_id(owner_slug: str) -> str:
    """A unique slug for a detached background task, tagged with its owner conversation. The
    random suffix is load-bearing: task dirs are keyed by this id, so a collision would
    silently drop a task.
    """
    base = owner_slug if is_slug(owner_slug) else slugify(owner_slug)
    return f"bg-{base}-{uuid.uuid4().hex[:8]}"


def now_iso() -> str:
    """This moment in the HOST's zone with its offset — two of them are compared through
    `stamps.instant`, never as text.
    """
    return datetime.now(UTC).astimezone().isoformat(timespec="seconds")
