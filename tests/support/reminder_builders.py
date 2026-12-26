"""Builders for the reminder layer: a run under stored reminders, the holds its transcript
recorded, and one reminder row as the hook stream carries it."""

from __future__ import annotations

import yaml

from helpers import seed_local_reminders, server_for, set_capabilities
from rsched.engine.loop.runtime import run_routine
from rsched.execution import utils_run
from rsched.hooks import mirror
from rsched.hooks import store as hookstore
from rsched.runs.transcript import read_events
from rsched.utils import catalog, library
from scripted_run import TS


def run_with_reminders(make_routine, scripted, replies, *, local=(), dial="local", slug="remr",
                       **caps):
    """Run a routine whose own store holds `local` and whose `reminders` dial is `dial`, to an
    `ok` end: (its dir, the endpoint, the transcript's events)."""
    d = make_routine(slug=slug)
    set_capabilities(d, reminders=dial, **caps)
    if local:
        seed_local_reminders(d, list(local), {})
    return (d, *finish_run(d, scripted, replies))


def finish_run(routine_dir, scripted, replies):
    """Run an existing routine to an `ok` end: (the endpoint, the transcript's events)."""
    ep = scripted(replies)
    status, run_dir = run_routine(routine_dir, server_for(routine_dir), run_ts=TS)
    assert status == "ok", status
    return ep, read_events(run_dir / "transcript.jsonl")[0]


def observed(events) -> list[dict]:
    """Every observation's payload, in order."""
    return [e["payload"] for e in events if e["type"] == "observation"]


def reminder_holds(events) -> list[dict]:
    """The payload of every action a reminder held."""
    return [o for o in observed(events) if o.get("kind") == "reminder_hold"]


def stream_rows(home, rid: str) -> list:
    """Every hook row about the reminder `rid`, oldest first."""
    return [h for h in hookstore.read_hooks(home) if h.source == "reminder" and h.id == rid]


def record_on_stream(home, reminder, *, by: str, target: str = "", disposition: str = "") -> None:
    """The hook row a write leaves: `by` set `reminder` on itself, or on `target`."""
    mirror.record_reminder(home, record=reminder.as_record(), routine=by, run_id=f"{by}:1",
                           target=target, disposition=disposition)


def routine_holding(tmp_path, slug, rows, *, enabled=True):
    """The directory of an installed routine `slug` whose store and stream hold `rows`."""
    d = tmp_path / "routines" / slug
    (d / "state").mkdir(parents=True, exist_ok=True)
    (d / "routine.yaml").write_text(
        yaml.safe_dump({"name": slug, "slug": slug, "enabled": enabled}), encoding="utf-8")
    seed_local_reminders(d, rows, {})
    return d


def outside_util(libraries_home, name: str, *, ingests: str = "", calls: str = "(none)") -> None:
    """A library util whose header says it brings in `ingests` from outside, and what it calls."""
    d = libraries_home / "utils" / name
    d.mkdir(parents=True, exist_ok=True)
    extra = f"ingests: {ingests}\n" if ingests else ""
    (d / "main.py").write_text(
        f'"""{name} — t.\n\nusage: gu {name} [send TEXT]\ncalls: {calls}\ntags: t\n'
        f'secrets: (none)\nnet: outbound\nfs: none\n{extra}"""\n', encoding="utf-8")


def outside_run(make_routine, scripted, monkeypatch, replies, *, prepare=None):
    """Run a routine beside a `fetcher` that ingests web content and a `notifier` that sends:
    (its dir, every observation). `prepare(dir, server)` sets it up further before the run."""
    monkeypatch.setattr(library, "exists", lambda home, name: True)
    monkeypatch.setattr(catalog, "list_utils", lambda home: [])
    monkeypatch.setattr(utils_run, "run_util", lambda home, name, args, **_kw: (0, "ok", ""))
    d = make_routine(slug="outside")
    server = server_for(d)
    outside_util(server.libraries_home, "fetcher", ingests="web")
    outside_util(server.libraries_home, "notifier")
    if prepare:
        prepare(d, server)
    _ep, events = finish_run(d, scripted, replies)
    return d, observed(events)
