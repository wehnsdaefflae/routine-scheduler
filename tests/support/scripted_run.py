"""Builders for a SCRIPTED end-to-end engine run — the hermetic server, the generic effectful
action, and the one call that runs a routine against scripted replies and hands back its
transcript. Sixteen test modules imported these from `test_loop`, which made a 3,242-line test
file the owner of the fast suite's most-shared builders; a private helper of one test file
should not have a second owner (D256). They are here rather than in `helpers.py` because that
module is at 307 of the 350-line bar and these would cross it, which D256's own entry
anticipates.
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


def _library_permission(server: ServerConfig, slug: str, requires_yaml: str) -> None:
    """Drop a LIBRARY permission carrying a requires: block — the reserved-util vocabulary
    and the doc denials name; enforcement reads the routine's own capabilities."""
    server.permissions_home.mkdir(parents=True, exist_ok=True)
    (server.permissions_home / f"{slug}.md").write_text(
        f"---\ntags: [a, b, c]\n{requires_yaml}\n---\n# permission: {slug} — test doc\nbody\n",
        encoding="utf-8")


def _server(routine_dir, *, util_authoring: str | None = "never") -> ServerConfig:
    # hermetic: the library holds only what a test declares (no utils) → sub-workflows use
    # the builtin fallback body; util actions on a missing name return a "missing"
    # observation. write_util rides the routine's CAPABILITIES: confirm defaults to "never"
    # here (the legacy "false") so write_util tests don't block on approval; pass
    # util_authoring=None to switch write_util off entirely. Both halves, as the shipped
    # util-authoring doc requires them: create-only would refuse every REVISION these tests
    # simulate by patching `library.exists`.
    s = server_for(routine_dir)
    caps_actions = ["memory_read", "memory_write"]
    if util_authoring is not None:
        _library_permission(s, "util-authoring",
                            "requires:\n  actions: [write_util, revise_util]")
        caps_actions = ["write_util", "revise_util", *caps_actions]
        set_capabilities(routine_dir, actions=caps_actions, confirm=util_authoring)
    else:
        set_capabilities(routine_dir, actions=caps_actions)
    return s


def probe(say="Doing work."):
    """A generic successful effectful action."""
    return write_file("state/probe.txt", content="probe", say=say)


def _run(make_routine, scripted, replies, *, slug="testr", ts=TS, **routine_kwargs):
    d = make_routine(slug=slug, **routine_kwargs)
    ep = scripted(replies)
    status, run_dir = run_routine(d, _server(d), run_ts=ts)
    events, _ = read_events(run_dir / "transcript.jsonl")
    return d, ep, status, run_dir, events
