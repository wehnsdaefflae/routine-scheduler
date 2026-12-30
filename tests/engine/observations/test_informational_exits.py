"""A call that keeps failing is counted, and the repeat-failure rule speaks on the second. A util or
script may DECLARE exit codes that are information and no failure, in an `informational-exits:`
header line: those exact codes stop counting, the run still sees them, and nothing else about a
failure is silenced (F711)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from helpers import prompt_text, server_for
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.outcome import declared_informational, failure_tally_key
from rsched.reminders import assist_stats
from rsched.runs import transcript
from rsched.runs.transcript import is_informational_exit, read_events
from scripted_endpoint import finish

TS = "20260905-190000"

POLLER = '''"""poller — poll a detached gate.
usage: poller --stamp S
informational-exits: 2
net: none
fs: roots
secrets: (none)
tags: test
"""
print("running")
'''


def _script(routine_dir, name, body):
    (routine_dir / "scripts").mkdir(exist_ok=True)
    (routine_dir / "scripts" / f"{name}.py").write_text(body, encoding="utf-8")


def _rule(server):
    """The library rule whose assist IS the repeat-failure detector."""
    home = server.rules_home
    home.mkdir(parents=True, exist_ok=True)
    (home / "fix-the-cause.md").write_text(
        "---\ntags: [a, b, c]\nassists:\n  - id: m\n    moment: observation\n"
        "    predicate: repeated-failure\n    payload: remind\n"
        "    line: change route now\n---\n# rule: fix-the-cause — s\nbody\n",
        encoding="utf-8")


def _hold(routine_dir, slugs):
    path = routine_dir / "routine.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw["rules"] = slugs
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")


def poll(name="poller"):
    return {"say": "Polling the detached gate.", "kind": "script", "name": name,
            "args": ["--stamp", "s-1"]}


def _run_polls(make_routine, scripted, monkeypatch, body, *, exit_code=2):
    """A routine holding fix-the-cause runs its own script three times, each returning `exit_code`:
    `(routine dir, endpoint, run dir)`."""
    d = make_routine(slug="pollr")
    server = server_for(d)
    _rule(server)
    _hold(d, ["fix-the-cause"])
    _script(d, "poller", body)
    monkeypatch.setattr("rsched.execution.scripts.run_script",
                        lambda rd, name, args, **kw: (exit_code, "running", ""))
    ep = scripted([poll(), poll(), poll(), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    return d, ep, run_dir


# --- the declaration ------------------------------------------------------------------------

@pytest.mark.parametrize(("line", "expected"), [
    ("informational-exits: 2", {2}),
    ("informational-exits: 2, 3", {2, 3}),
    ("informational-exits: 2 (a poll in progress), 3 — bad call shape", {2, 3}),
    ("informational-exits: 0", set()),
    ("informational-exits: none", set()),
    ("informational-exits: 2, lots", {2}),
    ("exit: 0 release · 1 restore · 2 unfinished", set()),
    ("net: none", set()),
], ids=["one", "two", "annotated", "zero, which is no failure", "none", "half readable",
        "the prose line", "undeclared"])
def test_the_header_line_is_read_from_the_source(line, expected):
    """The numbers in it, whatever prose stands beside them; the readable half of a bad line counts."""
    src = f'"""thing — a tool.\nusage: thing\n{line}\ntags: test\n"""\nprint(1)\n'
    assert declared_informational(src) == expected


@pytest.mark.parametrize("src", ["", "no docstring here"])
def test_source_that_cannot_be_parsed_is_not_a_declaration(src):
    assert declared_informational(src) == frozenset()


# --- the detector, end to end ---------------------------------------------------------------

def test_three_declared_polls_do_not_trip_the_detector(make_routine, scripted, monkeypatch):
    """A poll that answers "not yet" is working as designed. Only the count is spared: the run still
    reads the code in its observation."""
    d, ep, run_dir = _run_polls(make_routine, scripted, monkeypatch, POLLER)
    shown = prompt_text(ep)
    assert "[RULE fix-the-cause" not in shown
    assert not assist_stats.state_path(d).exists()
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert [e["payload"]["exit"] for e in events if e["type"] == "observation"
            and e["payload"].get("kind") == "script"] == [2, 2, 2]


def test_the_same_polls_undeclared_still_trip_it(make_routine, scripted, monkeypatch):
    """The control: the declaration spares the call, and not the polling shape."""
    body = POLLER.replace("informational-exits: 2\n", "")
    _d, ep, _run_dir = _run_polls(make_routine, scripted, monkeypatch, body)
    shown = prompt_text(ep)
    assert "[RULE fix-the-cause — the same call has now failed twice this run]" in shown
    assert "change route now" in shown


def test_an_undeclared_code_from_a_declaring_script_still_trips_it(
        make_routine, scripted, monkeypatch):
    """The script declares 2 and exits 1."""
    _d, ep, _run_dir = _run_polls(make_routine, scripted, monkeypatch, POLLER, exit_code=1)
    assert "[RULE fix-the-cause — the same call has now failed twice this run]" in prompt_text(ep)


# --- the stamp the kept transcript carries --------------------------------------------------

def _script_observations(run_dir):
    events, _ = read_events(run_dir / "transcript.jsonl")
    return [e["payload"] for e in events
            if e["type"] == "observation" and e["payload"].get("kind") == "script"]


def test_a_declared_exit_is_marked_on_the_observation_the_run_keeps(
        make_routine, scripted, monkeypatch):
    """The declaration lives in the callee's docstring, which no reader of a KEPT transcript can
    go back and read — so the engine records the answer where every later reader finds it."""
    _d, _ep, run_dir = _run_polls(make_routine, scripted, monkeypatch, POLLER)
    seen = _script_observations(run_dir)
    assert [o["exit"] for o in seen] == [2, 2, 2]
    assert all(is_informational_exit(o) for o in seen)


def test_an_undeclared_exit_is_not_marked(make_routine, scripted, monkeypatch):
    """The control: the mark follows the declaration, not the shape of the call."""
    body = POLLER.replace("informational-exits: 2\n", "")
    _d, _ep, run_dir = _run_polls(make_routine, scripted, monkeypatch, body)
    seen = _script_observations(run_dir)
    assert [o["exit"] for o in seen] == [2, 2, 2]
    assert not any(is_informational_exit(o) for o in seen)


def test_the_mark_is_absent_from_an_ordinary_observation(make_routine, scripted, monkeypatch):
    """A field nobody needs is a field nobody writes: exit 0 carries nothing."""
    _d, _ep, run_dir = _run_polls(make_routine, scripted, monkeypatch, POLLER, exit_code=0)
    seen = _script_observations(run_dir)
    assert [o["exit"] for o in seen] == [0, 0, 0]
    assert all(transcript.INFORMATIONAL not in o for o in seen)


# --- the seam itself ------------------------------------------------------------------------

def _ctx(home):
    return SimpleNamespace(server=SimpleNamespace(libraries_home=home))


def _util_ctx(monkeypatch, tmp_path, src):
    monkeypatch.setattr("rsched.utils.library.read_util", lambda home, name: src)
    return _ctx(tmp_path)


def test_a_util_may_declare_informational_exits_too(monkeypatch, tmp_path):
    """The library's header is read the same way."""
    src = ('"""probe — look something up.\nusage: gu probe X\ninformational-exits: 2\n'
           'net: none\nfs: none\ntags: test\n"""\n')
    ctx = _util_ctx(monkeypatch, tmp_path, src)
    action = {"kind": "util", "name": "probe"}
    assert failure_tally_key(ctx, action, {"kind": "util", "exit": 2}) == ""
    assert failure_tally_key(ctx, action, {"kind": "util", "exit": 1}) == "util:probe"


def test_a_declared_exit_never_silences_a_real_failure(monkeypatch, tmp_path):
    """It is spared only when it is the only thing wrong: an error, a refusal, a declined secret, a
    failed selftest or one bad file in a batch still counts."""
    src = ('"""probe — look something up.\nusage: gu probe X\ninformational-exits: 2\n'
           'net: none\nfs: none\ntags: test\n"""\n')
    ctx = _util_ctx(monkeypatch, tmp_path, src)
    action = {"kind": "util", "name": "probe"}
    for obs in ({"kind": "util", "exit": 2, "error": "boom"},
                {"kind": "util", "exit": 2, "rejected": True},
                {"kind": "util", "exit": 2, "declined": ["TOKEN"]},
                {"kind": "util", "exit": 2, "selftest_ok": False},
                {"kind": "util", "exit": 2, "files": [{"path": "a", "error": "nope"}]}):
        assert failure_tally_key(ctx, action, obs) == "util:probe", obs


def test_a_clean_observation_is_never_tallied(monkeypatch, tmp_path):
    ctx = _util_ctx(monkeypatch, tmp_path, "")
    assert failure_tally_key(ctx, {"kind": "util", "name": "probe"},
                             {"kind": "util", "exit": 0}) == ""


def test_an_unreadable_source_leaves_the_exit_counting(monkeypatch, tmp_path):
    """It fails closed, and costs no turn."""
    def boom(home, name):
        raise OSError("gone")

    monkeypatch.setattr("rsched.utils.library.read_util", boom)
    assert failure_tally_key(_ctx(tmp_path), {"kind": "util", "name": "probe"},
                             {"kind": "util", "exit": 2}) == "util:probe"


def test_a_kind_that_is_not_a_callee_is_tallied_as_before(tmp_path):
    """It has no header to read."""
    obs = {"kind": "write_file", "error": "no write root"}
    key = failure_tally_key(_ctx(tmp_path), {"kind": "write_file", "path": "a.md"}, obs)
    assert key.startswith("write_file:")
