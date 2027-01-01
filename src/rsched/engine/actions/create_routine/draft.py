"""A routine DESIGN, and the draft a conversation keeps of it between preview and approval.

`Design` is what one `create_routine` call asks for; its field names are the keys of the stored
draft and of a queued proposal. The draft (`state/routine-draft.json`, ONE per conversation — a
new design replaces it) is the design plus when, and in which reply, it was written.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop.run_context import RunContext

from . import carrynotes

DRAFT_RELPATH = Path("state") / "routine-draft.json"

#: The pattern a design is built on when the call names none.
DEFAULT_WORKFLOW = "general-task"

#: The draft keys that say which reply wrote it. They are no part of the design.
_LEG_KEYS = ("pid", "user_replies")


@dataclass(frozen=True)
class Design:
    """Every field the preview→approval round-trip is about, as one call carried them."""

    slug: str
    name: str
    instruction: str
    workflow: str
    pattern: str
    setup: list[str]
    done_when: list[str]
    finish_line: list[str]
    never: list[str]
    produces: list[str]
    carry_notes: list[str]

    @classmethod
    def from_action(cls, action: dict) -> Design:
        """The design a `create_routine` action carries: `target` is the new routine's slug
        and `prompt` its instruction, the generic fields the action reuses.
        """
        def text(key: str) -> str:
            return str(action.get(key) or "").strip()

        def lines(key: str) -> list[str]:
            raw = action.get(key)
            return [t.strip() for t in raw if isinstance(t, str) and t.strip()] \
                if isinstance(raw, list) else []

        return cls(slug=text("target"), name=text("name"), instruction=text("prompt"),
                   workflow=text("workflow") or DEFAULT_WORKFLOW, pattern=text("pattern"),
                   setup=lines("setup"), done_when=lines("done_when"),
                   finish_line=lines("finish_line"), never=lines("never"),
                   produces=lines("produces"),
                   carry_notes=carrynotes.requested(action.get("carry_notes")))

    def fields(self) -> dict[str, object]:
        """The design as the mapping a draft stores and a proposal queues."""
        return asdict(self)


def _path(ctx: RunContext) -> Path:
    return ctx.routine.dir / DRAFT_RELPATH


def load(ctx: RunContext) -> dict | None:
    """The conversation's stored draft, or None when it holds none."""
    record = read_json(_path(ctx))
    return record if isinstance(record, dict) and record.get("slug") else None


def store(ctx: RunContext, design: Design) -> dict:
    """Write `design` as the conversation's draft, replacing any other, and return the record."""
    record = {**design.fields(), "pid": os.getpid(), "user_replies": ctx.user_replies,
              "created_at": now_iso()}
    atomic_write_json(_path(ctx), record)
    return record


def discard(ctx: RunContext) -> None:
    _path(ctx).unlink(missing_ok=True)


def holds(record: dict, design: Design) -> bool:
    """Is the stored draft exactly this design? One changed field makes it another design."""
    return all(record.get(key) == value for key, value in design.fields().items())


def identity(record: dict) -> dict:
    """What makes a draft THIS draft: the design and the moment it was written."""
    return {key: value for key, value in record.items() if key not in _LEG_KEYS}


def unanswered(ctx: RunContext, record: dict) -> bool:
    """Was the draft written by this very reply, with nothing said by the user since?"""
    return record.get("pid") == os.getpid() and ctx.user_replies <= record["user_replies"]
