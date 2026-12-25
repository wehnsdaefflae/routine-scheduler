"""A tool parameter that SWALLOWED the ones written after it, put back before validation.

The model closes a long parameter with a mismatched tag (`</summary>` for `</parameter>`), the
provider's reader runs on to the next real closer, and the following fields arrive glued inside
the carrier and absent on the action — the run is then told a field it can see in its own reply
is missing. A false repair would eat text the model meant to write, so `repair` demands three
conditions and abandons the WHOLE repair, returning the action by identity, if any fails. Each
run that needed one files a `tool_param_salvaged` row: the action ran, so it is not blocked work.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.health.log import log_health_event
from rsched.health.stream import health_records

from .actionschema import ACTION_SCHEMA

if TYPE_CHECKING:                                  # pragma: no cover - typing only
    from rsched.engine.loop.run_context import RunContext

#: The health event this module files.
EVENT = "tool_param_salvaged"

#: Every real action field name. A restored name outside this set is prose, not a field.
_FIELDS: frozenset[str] = frozenset(ACTION_SCHEMA.get("properties") or {})

#: `</carrier>` + whitespace + the next parameter's opening tag. The carrier's own name is
#: filled in per field: a closer naming some OTHER tag is not this defect, and prose quoting
#: the broken shape must survive untouched.
_SWALLOW = '</{0}>[ \t\r\n]*(?=<parameter name=")'

#: The opening tag of a parameter the carrier swallowed, anchored at the start of what is left.
_OPEN = re.compile(r'^<parameter name="([A-Za-z_][A-Za-z0-9_]*)">')


def _value(text: str) -> object:
    """A swallowed parameter's text as the field's value: JSON when it parses (a list field
    arrives as its JSON rendering), else the text unchanged.
    """
    stripped = text.strip()
    if stripped[:1] in ("[", "{"):
        try:
            return json.loads(stripped)
        except ValueError:
            return text
    return text


def _chain(rest: str) -> list[tuple[str, str]] | None:
    """The `(name, text)` pairs packed into `rest`, or None if it is not that shape.

    Each parameter runs to its own closer + the next opener; the last runs to the end (it has
    no closer at all).
    """
    pairs: list[tuple[str, str]] = []
    while (opening := _OPEN.match(rest)) is not None:
        name = opening.group(1)
        body = rest[opening.end():]
        closer = re.search(_SWALLOW.format(re.escape(name)), body)
        if closer is None:
            pairs.append((name, body))
            return pairs
        pairs.append((name, body[:closer.start()]))
        rest = body[closer.end():]
    return pairs or None


def _carrier_match(action: dict) -> tuple[str, re.Match[str]] | None:
    """The field whose value swallowed the ones after it, with the match that found it.

    One search, so a caller that needs WHERE the swallow begins never re-derives it from the
    name and cannot disagree with this function about whether there is one.
    """
    for key, val in action.items():
        if isinstance(val, str):
            found = re.search(_SWALLOW.format(re.escape(key)), val)
            if found is not None:
                return key, found
    return None


def carrier(action: dict) -> str:
    """The field whose value swallowed the ones after it, or "" — the name the event records."""
    hit = _carrier_match(action)
    return hit[0] if hit else ""


def repair(action: dict) -> tuple[dict, list[str]]:
    """`action` with any swallowed parameters put back, and the names that were restored.

    The closer must name the field carrying it and be followed by a parameter opener; every
    restored name must be a real action field; and each must be EMPTY on the action — the
    salvage only fills a hole. Otherwise the action ITSELF comes back with an empty list.
    """
    hit = _carrier_match(action)
    if hit is None:
        return action, []
    key, split = hit
    text = str(action[key])
    pairs = _chain(text[split.end():])
    if not pairs:
        return action, []
    for name, _ in pairs:
        if name not in _FIELDS or action.get(name) not in ("", None, [], {}):
            return action, []
    fixed = {**action, key: text[:split.start()].rstrip()}
    for name, body in pairs:
        fixed[name] = _value(body)
    return fixed, [name for name, _ in pairs]


def _already_filed(ctx: RunContext) -> bool:
    """Whether this run already filed a salvage row. Fails OPEN, so it never silences the log."""
    try:
        return any(rec.get("event") == EVENT and rec.get("run_id") == ctx.run_id
                   for rec in reversed(health_records(Path(ctx.server.routines_home))))
    except Exception:
        return False


def record(ctx: RunContext, before: dict, fields: list[str]) -> None:
    """File one `tool_param_salvaged` row for this run.

    One row per run, not per turn: the per-turn record is the landed action on the transcript.
    Best-effort: a measurement must never cost the turn it measures.
    """
    if not fields:
        return
    try:
        if _already_filed(ctx):
            return
        named = ", ".join(fields)
        log_health_event(
            Path(ctx.server.routines_home), EVENT,
            routine=ctx.routine.slug,
            run_id=ctx.run_id,
            detail=(f"the tool call's `{carrier(before)}` swallowed {named}: the model closed "
                    f"it with its own tag name instead of `</parameter>`. Restored before "
                    f"validation."),
            carrier=carrier(before), fields=named, turn=ctx.turn + 1,
            model=ctx.main_model or None)
    except Exception:
        return
