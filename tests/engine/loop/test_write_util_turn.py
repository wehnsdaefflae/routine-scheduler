"""A run writing a util: the documentation gate, the approval, the selftest that decides whether
anything is installed, and the edit mode that patches the source in place."""



import pytest

import rsched.execution.utils_run as ur
import rsched.utils.library as ul
from rsched.core.paths import atomic_write_json
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.render import format_observation
from rsched.runs.transcript import read_events
from scripted_endpoint import (
    finish,
)
from scripted_run import TS, probe, run_scripted, scripted_server


# Minimal util source that passes the write_util doc-standard gate (header_problems).
def util_src(name):
    return ('# /// script\n# ///\n'
            f'"""{name} — test util.\n\nusage: gu {name}\ntags: test, demo\n'
            'secrets: (none)\nnet: none\nfs: roots\n"""\n')


def _library(monkeypatch, **over) -> None:
    """Stand in for the utils library on disk: `over` replaces its functions by name."""
    monkeypatch.setattr(ul, "ensure_library", lambda home, remote="": None)
    for name, stand_in in over.items():
        monkeypatch.setattr(ul, name, stand_in)


def _write_util_observation(run_dir) -> dict:
    events, _ = read_events(run_dir / "transcript.jsonl")
    return next(e["payload"] for e in events
                if e["type"] == "observation" and e["payload"]["kind"] == "write_util")


def test_an_undocumented_util_is_refused_before_anyone_is_asked(make_routine, scripted, monkeypatch):
    """A util without tags, or reading a credential env var its secrets: line does not
    declare, is rejected BEFORE the approval ask and before any write — the observation
    names the fix (this is what lets the Settings page prompt for every needed secret)."""
    wrote = []
    monkeypatch.setattr(ul, "ensure_library", lambda home, remote="": None)
    monkeypatch.setattr(ul, "write_util_file", lambda *a: wrote.append(a))
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        {"say": "Create it.", "kind": "write_util", "name": "untagged",
         "content": ('"""untagged — x.\n\nusage: gu untagged\n"""\n'
                     'import os\nk = os.environ["FOO_API_KEY"]\n')},
        finish(status="partial", summary="util rejected by the doc gate"),
    ], slug="wugate")
    assert status == "partial" and wrote == []
    assert not any(e["type"] == "question" for e in events)     # gate fires before approval
    wu = next(e for e in events if e["type"] == "observation" and e["payload"]["kind"] == "write_util")
    assert wu["payload"]["header_ok"] is False
    assert any("tags" in p for p in wu["payload"]["problems"])
    assert any("FOO_API_KEY" in p for p in wu["payload"]["problems"])
    # the model reads a header violation AS one: "selftest FAILED" would send it debugging its
    # test logic instead of adding a header line
    rendered = format_observation(wu["payload"])
    assert "docstring HEADER violations" in rendered
    assert "FOO_API_KEY" in rendered and "tags" in rendered
    assert "selftest FAILED" not in rendered


def test_a_util_that_passes_its_selftest_is_installed_and_committed(make_routine, scripted, monkeypatch):
    seen = {}
    monkeypatch.setattr(ul, "ensure_library", lambda home, remote="": None)
    monkeypatch.setattr(ul, "exists", lambda home, name: False)  # always "creating"
    monkeypatch.setattr(ul, "write_util_file",
                        lambda home, name, content: seen.update(name=name, content=content))
    monkeypatch.setattr(ur, "selftest", lambda home, name, **k: (True, "selftest: ok"))
    monkeypatch.setattr("rsched.git.libgit.commit",
                        lambda home, msg, **kw: seen.update(commit=msg) or True)
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        {"say": "No util fits — creating one.", "kind": "write_util", "name": "adder",
         "content": util_src("adder")},
        finish(summary="created adder"),
    ], slug="wu")
    assert status == "ok"
    assert seen["name"] == "adder" and "create adder" in seen["commit"]
    wu = next(e for e in events if e["type"] == "observation" and e["payload"]["kind"] == "write_util")
    assert wu["payload"]["selftest_ok"] and wu["payload"]["created"]


@pytest.mark.parametrize("exists", [False, True], ids=["creation", "revision"])
def test_a_failed_selftest_installs_and_commits_nothing(make_routine, scripted, monkeypatch,
                                                        exists):
    """Only the STAGED name is ever written, so a concurrent `gu` caller sees neither a broken
    new util nor a broken revision of a live one, not even while the selftest runs."""
    written, committed = [], []
    _library(monkeypatch, exists=lambda home, name: exists,
             read_util=lambda home, name: util_src("adder") if exists else None,
             write_util_file=lambda home, name, content: written.append(name))
    monkeypatch.setattr(ur, "selftest", lambda home, name, **k: (False, "AssertionError: boom"))
    monkeypatch.setattr("rsched.git.libgit.commit",
                        lambda home, m, **kw: committed.append(m) or True)
    d = make_routine(slug="wubad")
    ep = scripted([
        {"say": "Write it.", "kind": "write_util", "name": "adder", "content": util_src("adder")},
        finish(status="partial", summary="util did not pass selftest"),
    ])
    status, run_dir = run_routine(d, scripted_server(d, util_authoring="creations" if exists
                                                     else "never"), run_ts=TS)
    assert status == "partial" and committed == []
    assert len(written) == 1 and written[0].startswith(ul.STAGING_PREFIX)
    wu = _write_util_observation(run_dir)
    assert wu["selftest_ok"] is False and "boom" in wu["output"]
    assert wu["reverted"] is True
    assert "selftest FAILED" in ep.calls[1]["messages"][-1]["content"]


@pytest.mark.parametrize("failure", ["fails", "raises"])
def test_a_failed_selftest_leaves_no_staged_util_behind(make_routine, scripted, monkeypatch,
                                                        failure):
    """On a real library: the throwaway copy goes with the attempt, however it ended."""
    staged = []

    def selftest(home, name, **_k):
        staged.append(home / "utils" / name)
        assert (staged[-1] / "main.py").is_file()
        if failure == "raises":
            raise OSError("the box ran out of memory")
        return False, "AssertionError: boom"

    monkeypatch.setattr(ur, "selftest", selftest)
    d = make_routine(slug="wustage")
    server = scripted_server(d, util_authoring="never")
    scripted([{"say": "Write it.", "kind": "write_util", "name": "adder",
               "content": util_src("adder")}, finish(status="partial", summary="no util")])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "partial" and len(staged) == 1
    left = {p.name for p in (server.libraries_home / "utils").iterdir()}
    assert not any(n.startswith(ul.STAGING_PREFIX) for n in left) and "adder" not in left
    assert not _write_util_observation(run_dir).get("selftest_ok")


def test_a_long_selftest_log_keeps_its_end(make_routine, scripted, monkeypatch):
    """A LONG selftest log is truncated head+tail, never head-sliced — the traceback's
    END (the AssertionError that explains the failure) must reach the observation."""
    long_output = ("exit 1\nstdout:\n" + "filler line\n" * 400
                   + "stderr:\nTraceback (most recent call last):\nAssertionError: THE-CAUSE")
    monkeypatch.setattr(ul, "ensure_library", lambda home, remote="": None)
    monkeypatch.setattr(ul, "exists", lambda home, name: False)
    monkeypatch.setattr(ul, "write_util_file", lambda home, name, content: None)
    monkeypatch.setattr(ur, "selftest", lambda home, name, **k: (False, long_output))
    _d, _ep, _status, _run_dir, events = run_scripted(make_routine, scripted, [
        {"say": "Create it.", "kind": "write_util", "name": "longbad",
         "content": util_src("longbad")},
        finish(status="partial", summary="selftest failed"),
    ], slug="wulong")
    wu = next(e for e in events if e["type"] == "observation" and e["payload"]["kind"] == "write_util")
    out = wu["payload"]["output"]
    assert len(out) < len(long_output)                    # it WAS truncated…
    assert out.endswith("AssertionError: THE-CAUSE")      # …but the tail survived
    assert "truncated" in out                             # and says so (head+tail marker)


def test_a_declined_util_is_never_written(make_routine, scripted, monkeypatch):
    monkeypatch.setattr(ul, "ensure_library", lambda home, remote="": None)
    monkeypatch.setattr(ul, "exists", lambda home, name: False)
    wrote = []
    monkeypatch.setattr(ul, "write_util_file", lambda *a: wrote.append(a))
    d = make_routine(slug="wuconfirm")
    qid = f"q-{TS}-1"
    atomic_write_json(d / "inbox" / f"answer-{qid}.json", {"qid": qid, "text": "decline"})
    server = scripted_server(d, util_authoring="always")   # grant with approval gate ON
    scripted([
        {"say": "Propose a util.", "kind": "write_util", "name": "risky", "content": util_src("risky")},
        finish(status="partial", summary="util declined"),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "partial" and wrote == []          # never written — user declined
    assert any(e["type"] == "question" for e in events)  # approval was requested (blocking)
    wu = next(e for e in events if e["type"] == "observation" and e["payload"]["kind"] == "write_util")
    assert wu["payload"]["declined"]
    assert wu["payload"]["answer"] == "decline"   # the verbatim answer rides along


def test_a_run_without_the_capability_cannot_write_a_util(make_routine, scripted):
    """write_util switched off in the capabilities → the call is rejected inside the
    schema-retry cycle (naming the covering permission), never becomes a turn, and the
    run continues."""
    d = make_routine(slug="ungranted")
    ep = scripted([
        {"say": "Try to write a util.", "kind": "write_util", "name": "sneaky", "content": "# x"},
        probe(),
        finish(summary="worked within grants"),
    ])
    status, run_dir = run_routine(d, scripted_server(d, util_authoring=None), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    errs = [e for e in events if e["type"] == "error"]
    assert len(errs) == 1 and errs[0]["payload"]["where"] == "schema"
    assert "util-authoring" in errs[0]["payload"]["message"]
    obs_kinds = [e["payload"]["kind"] for e in events if e["type"] == "observation"]
    assert "write_util" not in obs_kinds
    assert "switched OFF" in ep.calls[1]["messages"][-1]["content"]   # the model was told why


def test_a_revision_skips_the_approval_when_only_creations_ask(make_routine, scripted, monkeypatch):
    """confirm: revisions-only — revising an existing util skips the approval round
    (the selftest still gates the commit); the grants unit tests cover create-still-asks."""
    monkeypatch.setattr(ul, "ensure_library", lambda home, remote="": None)
    monkeypatch.setattr(ul, "exists", lambda home, name: True)          # a revision…
    # …that reaches nothing new: a widening revision is asked about at every level
    monkeypatch.setattr(ul, "read_util", lambda home, name: util_src("adder"))
    monkeypatch.setattr(ul, "write_util_file", lambda home, name, content: None)
    monkeypatch.setattr(ur, "selftest", lambda home, name, **k: (True, "selftest: ok"))
    monkeypatch.setattr("rsched.git.libgit.commit", lambda home, msg, **kw: True)
    d = make_routine(slug="wuauto")
    scripted([
        {"say": "Fix it.", "kind": "write_util", "name": "adder", "content": util_src("adder")},
        finish(summary="revised without a question"),
    ])
    status, run_dir = run_routine(d, scripted_server(d, util_authoring="creations"), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    assert not any(e["type"] == "question" for e in events)             # no approval round
    wu = next(e for e in events if e["type"] == "observation" and e["payload"]["kind"] == "write_util")
    assert wu["payload"]["selftest_ok"] and wu["payload"]["created"] is False


def test_a_util_name_that_is_a_path_never_reaches_the_library(make_routine, scripted):
    """A write_util whose name is not a kebab-case slug (a path, dots) is corrected inside
    the schema-retry cycle — it must never reach the library writer (traversal guard)."""
    d = make_routine(slug="wuslug")
    scripted([
        {"say": "Write outside the library.", "kind": "write_util",
         "name": "../../evil", "content": "# x"},
        probe(),
        finish(summary="stayed inside the rules"),
    ])
    status, run_dir = run_routine(d, scripted_server(d, util_authoring="always"), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    errs = [e for e in events if e["type"] == "error" and e["payload"]["where"] == "schema"]
    assert errs and "kebab-case" in errs[0]["payload"]["message"]
    obs_kinds = [e["payload"]["kind"] for e in events if e["type"] == "observation"]
    assert "write_util" not in obs_kinds


def test_edit_mode_patches_the_existing_source(make_routine, scripted, monkeypatch):
    """An anchor/replacement write_util patches the EXISTING source engine-side
    and the synthesized script rides the same selftest+commit gate."""
    source = util_src("adder") + "print('old behaviour')\n"
    seen = {}
    monkeypatch.setattr(ul, "ensure_library", lambda home, remote="": None)
    monkeypatch.setattr(ul, "exists", lambda home, name: True)
    monkeypatch.setattr(ul, "read_util", lambda home, name: source)
    monkeypatch.setattr(ul, "write_util_file",
                        lambda home, name, content: seen.update(name=name, content=content))
    monkeypatch.setattr(ur, "selftest", lambda home, name, **k: (True, "selftest: ok"))
    monkeypatch.setattr("rsched.git.libgit.commit",
                        lambda home, msg, **kw: seen.update(commit=msg) or True)
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        {"say": "3-line fix, no re-emit.", "kind": "write_util", "name": "adder",
         "anchor": "print('old behaviour')", "replacement": "print('new behaviour')"},
        finish(summary="patched adder in place"),
    ], slug="wuedit")
    assert status == "ok"
    assert seen["content"] == util_src("adder") + "print('new behaviour')\n"
    assert "revise adder" in seen["commit"]
    wu = next(e for e in events if e["type"] == "observation"
              and e["payload"]["kind"] == "write_util")
    assert wu["payload"]["selftest_ok"] and wu["payload"]["created"] is False


def test_a_missed_or_ambiguous_anchor_writes_nothing_and_says_why(make_routine, scripted, monkeypatch):
    """A missed anchor must not write anything — the observation teaches the verbatim-copy
    route (util show --full); an ambiguous anchor names the count and the all: escape."""
    source = util_src("adder") + "x = 1\nx = 1\n"
    wrote = []
    monkeypatch.setattr(ul, "ensure_library", lambda home, remote="": None)
    monkeypatch.setattr(ul, "exists", lambda home, name: True)
    monkeypatch.setattr(ul, "read_util", lambda home, name: source)
    monkeypatch.setattr(ul, "write_util_file", lambda *a: wrote.append(a))
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        {"say": "typo anchor", "kind": "write_util", "name": "adder",
         "anchor": "print('never there')", "replacement": "y"},
        {"say": "ambiguous anchor", "kind": "write_util", "name": "adder",
         "anchor": "x = 1", "replacement": "x = 2"},
        finish(status="partial", summary="edits refused"),
    ], slug="wueditbad")
    assert status == "partial" and wrote == []
    obs = [e["payload"] for e in events if e["type"] == "observation"
           and e["payload"]["kind"] == "write_util"]
    assert obs[0]["edit_failed"] and "--full" in obs[0]["reason"]
    assert obs[1]["edit_failed"] and "2×" in obs[1]["reason"] and "all" in obs[1]["reason"]


def test_edit_mode_cannot_create_and_replaces_every_match_when_told_to(make_routine, scripted, monkeypatch):
    """Edit mode cannot create — a missing util yields a teaching edit_failed, and the
    ambiguous-anchor escape hatch all: true replaces every occurrence when set."""
    source = util_src("adder") + "x = 1\nx = 1\n"
    seen = {}
    monkeypatch.setattr(ul, "ensure_library", lambda home, remote="": None)
    monkeypatch.setattr(ul, "exists", lambda home, name: name == "adder")
    monkeypatch.setattr(ul, "read_util",
                        lambda home, name: source if name == "adder" else None)
    monkeypatch.setattr(ul, "write_util_file",
                        lambda home, name, content: seen.update(content=content))
    monkeypatch.setattr(ur, "selftest", lambda home, name, **k: (True, "selftest: ok"))
    monkeypatch.setattr("rsched.git.libgit.commit", lambda home, msg, **kw: True)
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        {"say": "edit a ghost", "kind": "write_util", "name": "ghost",
         "anchor": "x = 1", "replacement": "x = 2"},
        {"say": "replace all", "kind": "write_util", "name": "adder",
         "anchor": "x = 1", "replacement": "x = 2", "all": True},
        finish(summary="all-mode edit landed"),
    ], slug="wueditall")
    assert status == "ok"
    obs = [e["payload"] for e in events if e["type"] == "observation"
           and e["payload"]["kind"] == "write_util"]
    assert obs[0]["edit_failed"] and "create a new one" in obs[0]["reason"]
    assert obs[1]["selftest_ok"]
    assert seen["content"] == util_src("adder") + "x = 2\nx = 2\n"
