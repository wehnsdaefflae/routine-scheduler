"""Builders for a SCRIPTED end-to-end engine run: the hermetic server, the generic effectful
action, and the one call that runs a routine against scripted replies and hands back its
transcript. What a reply may be is `scripted_endpoint.ScriptedEndpoint`'s contract; what each
builder guarantees is held by tests/harness/test_scripted_builders.py.
"""

from __future__ import annotations

from helpers import server_for, set_capabilities
from rsched.config import ServerConfig
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import write_file

TS = "20260708-070000"

#: A scripted reply keyed on this answers only the PARENT run: it is in the parent's STATE DIGEST,
#: while every child run's digest is the fixed "(child run — no routine state digest …)" sentinel.
PARENT = "(no previous runs)"


def library_permission(server: ServerConfig, slug: str, requires_yaml: str) -> None:
    """Drop a LIBRARY permission carrying a requires: block — the reserved-util vocabulary
    and the doc denials name; enforcement reads the routine's own capabilities."""
    server.permissions_home.mkdir(parents=True, exist_ok=True)
    (server.permissions_home / f"{slug}.md").write_text(
        f"---\ntags: [a, b, c]\n{requires_yaml}\n---\n# permission: {slug} — test doc\nbody\n",
        encoding="utf-8")


def scripted_server(routine_dir, *, util_authoring: str | None = "never") -> ServerConfig:
    """The server of a scripted run: hermetic, its library a sibling of the routines home holding
    only what a test puts there — a sub-workflow falls back to the builtin body, a util the test
    did not write is "missing". The routine may read and write memory and, unless
    `util_authoring` is None, write and revise utils under that `confirm` setting; "never"
    means no approval is waited for."""
    s = server_for(routine_dir)
    caps_actions = ["memory_read", "memory_write"]
    if util_authoring is not None:
        library_permission(s, "util-authoring",
                            "requires:\n  actions: [write_util, revise_util]")
        caps_actions = ["write_util", "revise_util", *caps_actions]
        set_capabilities(routine_dir, actions=caps_actions, confirm=util_authoring)
    else:
        set_capabilities(routine_dir, actions=caps_actions)
    return s


def probe(say="Doing work."):
    """A generic successful effectful action."""
    return write_file("state/probe.txt", content="probe", say=say)


def run_scripted(make_routine, scripted, replies, *, slug="testr", ts=TS, **routine_kwargs):
    """Run a routine made by `make_routine` (which takes `routine_kwargs`) to its end against
    `replies`: (its dir, the endpoint, the final status, the run dir, the transcript's events).
    A finish with no grounded action before it is deferred, so the shortest run that ends "ok"
    is `[probe(), finish()]`."""
    d = make_routine(slug=slug, **routine_kwargs)
    ep = scripted(replies)
    status, run_dir = run_routine(d, scripted_server(d), run_ts=ts)
    events, _ = read_events(run_dir / "transcript.jsonl")
    return d, ep, status, run_dir, events


# The names these builders had; an importer still using one moves to the name on the right.
_library_permission = library_permission
_server = scripted_server
_run = run_scripted
