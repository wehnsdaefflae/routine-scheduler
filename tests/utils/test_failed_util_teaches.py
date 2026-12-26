"""What an agent reads after a util call: a failed one names its repair, keeps the end of its trace and
names a connection it lacks as something to ask for, and `util show` hands over the source."""

from types import SimpleNamespace

import pytest

import util_call_ctx
from helpers import needs_uv
from rsched.engine.actions.exec_env import unbound_connection_request
from rsched.engine.actions.utilcall import do_util
from rsched.engine.observations.render import format_observation
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.utils import library


def _ctx(home, grants=None):
    """The shared util-call stand-in as a TOP-LEVEL run's, which composing a jail asks for."""
    ctx = util_call_ctx.call_ctx(home, grants)
    ctx.depth = 0
    return ctx

FAILING_UTIL = '''# /// script
# dependencies = []
# ///
"""boomer — always fails (test fixture).

usage: gu boomer
"""
import sys
print("start-of-trace " + "x" * 12000 + " end-of-trace", file=sys.stderr)
sys.exit(3)
'''

ALWAYS_FAILS_NEEDING_GOOGLE = (
    "# /// script\n# dependencies = []\n# ///\n"
    '"""gapi — needs a bound Google connection.\n\n'
    "usage: gu gapi [--json]\n"
    "calls: (none)\n"
    "secrets: GOOGLE_ACCESS_TOKEN\n"
    "tags: demo, testing\n"
    "net: none\nfs: roots\n"
    '"""\n'
    'import sys\n'
    'print("$GOOGLE_ACCESS_TOKEN is not set", file=sys.stderr); sys.exit(1)\n'
)


def test_failed_util_observation_teaches_usage():
    obs = {"kind": "util", "name": "demo", "args": [], "exit": 2,
           "stdout": "", "stderr": "usage error",
           "usage": "usage: gu demo TARGET [--json]",
           "hint": "pass every argument in `args` as a JSON array of strings"}
    text = format_observation(obs)
    assert "[usage] usage: gu demo TARGET" in text and "[hint]" in text


def test_util_show_returns_source(tmp_path):
    """`util show <name>` is write_util's read counterpart — repair needs the source."""
    library.ensure_library(tmp_path)
    library.write_util_file(tmp_path, "demo", '"""demo — demo.\n\nusage: gu demo\n"""\nX = 1\n')
    obs = do_util({"kind": "util", "name": "show", "args": ["demo"]}, _ctx(tmp_path))
    assert obs["target"] == "demo" and "X = 1" in obs["source"]
    text = format_observation(obs)
    # the observation teaches BOTH repair routes: full rewrite and in-place anchor edit
    assert "revise it with" in text and "'anchor'/'replacement'" in text and "X = 1" in text
    # unknown / traversal-shaped targets → a missing observation, never a file read
    for bad in ("ghost", "../secrets", ""):
        obs = do_util({"kind": "util", "name": "show", "args": [bad]}, _ctx(tmp_path))
        assert obs.get("missing") is True, bad
        assert "demo" in obs["available"]


@needs_uv
@pytest.mark.slow     # waits for two util runs through uv
def test_failed_util_teaches_repair_and_keeps_trace_tail(tmp_path):
    """A nonzero exit carries the repair path (show → fix → write_util, or a deferred
    ask_user for environmental walls) and preserves the traceback's END through truncation."""
    library.ensure_library(tmp_path)
    library.write_util_file(tmp_path, "boomer", FAILING_UTIL)
    obs = do_util({"kind": "util", "name": "boomer", "args": []}, _ctx(tmp_path))
    assert obs["exit"] == 3
    assert '"show"' in obs["hint"] and "write_util" in obs["hint"] and "ask_user" in obs["hint"]
    assert "end-of-trace" in obs["stderr"]        # the tail survives truncation
    assert len(obs["stderr"]) < 12000             # …but the whole flood does not
    # without a write_util grant the hint routes to escalation, not self-repair
    obs2 = do_util({"kind": "util", "name": "boomer", "args": []}, _ctx(tmp_path, GrantPolicy()))
    assert "cannot revise utils" in obs2["hint"] and "corrected script" not in obs2["hint"]


def test_missing_connection_is_named_as_a_requestable_entity(tmp_path):
    """A util that needs a CONNECTION this routine does not bind is not broken, it is ungranted: the
    route names the one-click request, so the agent asks instead of explaining it in prose."""
    library.ensure_library(tmp_path)
    library.write_util_file(tmp_path, "gapi", ALWAYS_FAILS_NEEDING_GOOGLE)
    route = unbound_connection_request(_ctx(tmp_path), "gapi")
    assert "connection:google" in route
    assert "GOOGLE_ACCESS_TOKEN" in route and "ask_user" in route
    assert "in prose" in route                      # …and says not to just narrate it


def test_a_bound_connection_produces_no_request_route(tmp_path):
    """The route appears only when the binding is genuinely MISSING — a routine that already
    binds the provider must not be given misleading grant advice."""
    library.ensure_library(tmp_path)
    library.write_util_file(tmp_path, "gapi", ALWAYS_FAILS_NEEDING_GOOGLE)
    ctx = _ctx(tmp_path)
    ctx.routine = SimpleNamespace(slug="demo", dir=tmp_path, fs_read_roots=[],
                                  fs_write_roots=[], connections={"google": "personal"},
                                  machines=[])
    assert unbound_connection_request(ctx, "gapi") == ""
    # …and so must one holding it for THIS run: the token was injected, so asking again
    # would put the user's own allow-now back in front of them
    ctx = _ctx(tmp_path)
    ctx.granted_now = frozenset({"connection:google"})
    ctx.grant_args = {"connection:google": "personal"}
    assert unbound_connection_request(ctx, "gapi") == ""


def test_a_util_needing_no_connection_produces_no_route(tmp_path):
    """Every other failing util keeps the plain repair hint — no grant noise."""
    library.ensure_library(tmp_path)
    library.write_util_file(tmp_path, "boomer", FAILING_UTIL)
    assert unbound_connection_request(_ctx(tmp_path), "boomer") == ""


@needs_uv
def test_the_failing_util_hint_carries_the_connection_route(tmp_path, monkeypatch):
    """End to end: the route rides the hint of a REAL failed call, ahead of the generic
    repair text (the binding is the actual fix)."""
    monkeypatch.delenv("GOOGLE_ACCESS_TOKEN", raising=False)
    library.ensure_library(tmp_path)
    library.write_util_file(tmp_path, "gapi", ALWAYS_FAILS_NEEDING_GOOGLE)
    obs = do_util({"kind": "util", "name": "gapi", "args": []}, _ctx(tmp_path))
    assert obs["exit"] != 0
    assert obs["hint"].startswith("This util needs a bound google connection")
    assert "connection:google" in obs["hint"]
