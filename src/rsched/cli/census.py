"""`rsched census`: what this instance uses of its vocabularies, and what it never uses.

It counts action kinds, side fields, config keys, capability values and health events over the
retained transcripts, every `routine.yaml` and the health stream, each with its number of distinct
subjects. Read-only.

An alias kind lands as the util call it spells, so it is counted from the event's `spelled` mark
in addition to that call: the `util` count is every util call however it was written.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

from rsched.config import ServerConfig
from rsched.config.routine import TOP_KEYS
from rsched.core.paths import read_jsonl, read_yaml
from rsched.engine.actions.actions import SIDE_FIELDS
from rsched.engine.actions.actionschema import KINDS
from rsched.health.stream import HEALTH_EVENTS_FILE
from rsched.health.vocab import EVENTS

from . import instance


class _Tally:
    """How often each name was seen, and by how many subjects."""

    def __init__(self) -> None:
        self.count: Counter[str] = Counter()
        self.where: defaultdict[str, set[str]] = defaultdict(set)

    def add(self, name: str, subject: str) -> None:
        self.count[name] += 1
        self.where[name].add(subject)

    def section(self, known: tuple[str, ...] | frozenset[str] | None) -> dict:
        """The report's rows, most used first — and the unused entries of a `known` vocabulary."""
        used = [{"name": n, "count": c, "subjects": len(self.where[n])}
                for n, c in self.count.most_common()]
        return {"used": used, **({} if known is None else
                                 {"never": sorted(set(known) - set(self.count))})}


def _subjects(home: Path, unreadable: list[str]) -> Iterator[Path]:
    """The subject directories in one home. A home a sandboxed caller may stat but not list is
    added to `unreadable`: a count over it must not read as the count of an empty one.
    """
    if not home.is_dir():
        return
    try:
        subjects = sorted(p for p in home.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError as exc:
        unreadable.append(f"{home}: {exc}")
        return
    yield from subjects


def _actions(path: Path, since: str) -> Iterator[dict]:
    """Every landed `assistant_action` event in one transcript (plain or rotated) from `since` on.

    Lines are screened as bytes before any is parsed, which `transcript.read_events` does not
    do: a census reads every retained run.
    """
    try:
        with (gzip.open(path, "rb") if path.suffix == ".gz" else path.open("rb")) as fh:
            for raw in fh:
                if b'"assistant_action"' not in raw:
                    continue
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                if (isinstance(ev, dict) and ev.get("type") == "assistant_action"
                        and str(ev.get("ts", "")) >= since and isinstance(ev.get("payload"), dict)):
                    yield ev
    except (OSError, EOFError):
        return


def _scan_transcripts(server: ServerConfig, since: str, days: int, kinds: _Tally,
                      sides: _Tally, unreadable: list[str]) -> int:
    """Count every landed action's kind and side fields; returns how many transcripts were read."""
    oldest_mtime, transcripts = time.time() - (days + 1) * 86400, 0
    for home in (server.routines_home, server.conversations_home):
        for subject in _subjects(home, unreadable):
            for path in sorted((subject / "runs").rglob("transcript.jsonl*")):
                if path.suffix not in {".jsonl", ".gz"} or path.stat().st_mtime < oldest_mtime:
                    continue
                transcripts += 1
                for event in _actions(path, since):
                    action = event["payload"]
                    kinds.add(str(action.get("kind")), subject.name)
                    if spelled := event.get("spelled"):
                        kinds.add(str(spelled), subject.name)
                    for field in (f for f in SIDE_FIELDS if action.get(f)):
                        sides.add(field, subject.name)
    return transcripts


def _scan_configs(server: ServerConfig, keys: _Tally, caps: _Tally,
                  unreadable: list[str]) -> int:
    """Count every config's top-level keys and capability values; returns how many were read."""
    configs = 0
    for home in (server.routines_home, server.conversations_home, server.background_home):
        for subject in _subjects(home, unreadable):
            try:
                raw = read_yaml(subject / "routine.yaml", {})
            except (OSError, yaml.YAMLError):
                continue
            if not isinstance(raw, dict) or not raw:
                continue
            configs += 1
            for key in raw:
                keys.add(str(key), subject.name)
            held = raw.get("capabilities")
            for cap, value in (held.items() if isinstance(held, dict) else ()):
                for one in value if isinstance(value, list) else [value]:
                    caps.add(f"{cap}={one}" if isinstance(one, str | int | bool) else cap,
                             subject.name)
    return configs


def census(server: ServerConfig, days: int) -> dict:
    """The whole report over the last `days` days, as the document `--json` prints. `unreadable`
    names the homes the counts could not reach.
    """
    since = (datetime.now(tz=UTC) - timedelta(days=days)).date().isoformat()
    kinds, sides, keys, caps, events = _Tally(), _Tally(), _Tally(), _Tally(), _Tally()
    unreadable: list[str] = []
    transcripts = _scan_transcripts(server, since, days, kinds, sides, unreadable)
    configs = _scan_configs(server, keys, caps, unreadable)
    for row in read_jsonl(server.routines_home / ".control" / HEALTH_EVENTS_FILE):
        if str(row.get("ts", "")) >= since:
            events.add(str(row.get("event")), str(row.get("routine", "")))
    return {"days": days, "since": since, "transcripts": transcripts, "configs": configs,
            "unreadable": sorted(set(unreadable)),
            "action_kinds": kinds.section(KINDS), "side_fields": sides.section(SIDE_FIELDS),
            "config_keys": keys.section(TOP_KEYS), "capabilities": caps.section(None),
            "health_events": events.section(frozenset(EVENTS))}


def cmd_census(args: argparse.Namespace) -> int:
    """Print the census as lines, or as one JSON document."""
    doc = census(instance.load_server("server config"), args.days)
    for line in doc["unreadable"]:
        print(f"home could not be read, so its subjects are not counted: {line}",
              file=sys.stderr)
    if args.json:
        print(json.dumps(doc, indent=2))
        return 0
    print(f"census since {doc['since']} ({doc['days']} days, {doc['transcripts']} transcripts, "
          f"{doc['configs']} configs) — count · routines/conversations/tasks · name")
    for title in ("action_kinds", "side_fields", "config_keys", "capabilities", "health_events"):
        section = doc[title]
        print(f"\n{title}:")
        for row in section["used"]:
            print(f"  {row['count']:>8}  {row['subjects']:>4}  {row['name']}")
        if "never" in section:
            print(f"  never used: {', '.join(section['never']) or '—'}")
    return 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `census`."""
    ce = sub.add_parser("census", help="what this instance uses — and never uses — of its "
                                       "action kinds, side fields, config keys and health events")
    ce.add_argument("--days", type=int, default=60, help="window in days (default 60)")
    ce.add_argument("--json", action="store_true", help="one JSON document instead of lines")
    ce.set_defaults(fn=cmd_census)
