"""What `write_util` refuses and why it says so: recreating a util the user deleted, a source file
outside the readable roots, a source given twice; and that an accepted source lands byte for byte."""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ctx_builders import make_ctx
from helpers import needs_uv
from rsched.core.paths import atomic_write_json, resolve_rel
from rsched.endpoints.base import Completion
from rsched.engine.actions.authoring import recreate_denial
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.render import format_observation
from rsched.git import libgit
from rsched.library import seed_sync
from rsched.runs.transcript import read_events
from rsched.utils import library
from scripted_endpoint import finish

TS = "20260717-120000"
UTIL_BODY = '''# /// script
# dependencies = []
# ///
"""doomed — a test util.

usage: gu doomed [--selftest]
tags: test
net: none
fs: roots
"""
import sys
if "--selftest" in sys.argv:
    print("selftest: ok", file=sys.stderr)
    sys.exit(0)
print("hi")
'''


def _seed_deleted_util(home, name="doomed"):
    library.ensure_library(home)
    library.write_util_file(home, name, UTIL_BODY)
    libgit.commit(home, f"create {name}", routines_home=None)
    shutil.rmtree(library.util_dir(home, name))
    libgit.commit(home, f"delete util {name} via web", routines_home=None)


def _loop(home, *, depth=0, grants=None):
    ctx = SimpleNamespace(server=SimpleNamespace(libraries_home=home), depth=depth)
    return SimpleNamespace(ctx=ctx, allowed_tools=None, grants=grants)


def _wu(name):
    return {"say": "s", "kind": "write_util", "name": name, "content": UTIL_BODY}


def test_recreate_denial_matrix(tmp_path):
    from rsched.permissions.grantpolicy import GrantPolicy

    _seed_deleted_util(tmp_path)
    library.write_util_file(tmp_path, "alive", UTIL_BODY)

    assert recreate_denial(_loop(tmp_path), {"say": "s", "kind": "util", "name": "doomed"}) == []
    assert recreate_denial(_loop(tmp_path), _wu("alive")) == []          # revision, not recreate
    assert recreate_denial(_loop(tmp_path), _wu("brand-new")) == []      # never existed
    assert recreate_denial(_loop(tmp_path, depth=1), _wu("doomed")) == []  # a child run is declined elsewhere
    denial = recreate_denial(_loop(tmp_path), _wu("doomed"))
    assert denial and "DELETED" in denial[0] and "doomed" in denial[0]
    assert 'request: "recreate:doomed"' in denial[0]   # the correction routes to a request
    # an allow-now decision THIS run — the recreate:<slug> grant entity — unblocks it
    granted = GrantPolicy().with_overlay({"recreate:doomed"}, set())
    assert recreate_denial(_loop(tmp_path, grants=granted), _wu("doomed")) == []
    # …a this-run decline or a forever tombstone keeps it shut, WITHOUT re-routing to a request
    denied_now = GrantPolicy().with_overlay(set(), {"recreate:doomed"})
    assert "THIS RUN" in recreate_denial(_loop(tmp_path, grants=denied_now), _wu("doomed"))[0]
    tomb = GrantPolicy(denied=frozenset({"recreate:doomed"}))
    assert "PERMANENTLY" in recreate_denial(_loop(tmp_path, grants=tomb), _wu("doomed"))[0]


def test_denial_rides_the_schema_retry_cycle(tmp_path):
    """action_candidate reports the denial as a validation problem — corrected in-cycle,
    never dispatched, exactly like a capability denial."""
    from rsched.engine.models.judge import action_candidate

    _seed_deleted_util(tmp_path)
    completion = Completion(parsed=_wu("doomed"), text="")
    candidate, problems = action_candidate(_loop(tmp_path), completion)
    assert candidate["kind"] == "write_util"
    assert problems and "DELETED" in problems[0]


@needs_uv
def test_ask_then_recreate_flow(make_routine, scripted):
    """End-to-end: write_util on a deleted slug is corrected in-cycle (no turn), the model
    files a blocking access request for recreate:<slug>, the user allows it for this run,
    the retry goes through — and the decision is visible in the transcript as a normal
    answered blocking record."""
    from scripted_run import scripted_server

    d = make_routine(slug="guardian", budgets={"ask_timeout_min": 1})
    server = scripted_server(d)   # confirm "never": the recreate rule must gate on its own
    _seed_deleted_util(server.libraries_home)

    def answer_soon():
        deadline = time.time() + 10
        while time.time() < deadline:
            recs = list((d / "questions" / "pending").glob("*.json"))
            if recs:
                from rsched.core.paths import read_json
                rec = read_json(recs[0])
                assert rec["type"] == "request" and rec["request"] == ["recreate:doomed"]
                atomic_write_json(d / "inbox" / f"answer-{rec['qid']}.json",
                                  {"qid": rec["qid"], "decision": "allow_now",
                                   "text": "allow now", "source": "web"})
                return
            time.sleep(0.02)

    t = threading.Thread(target=answer_soon)
    t.start()
    scripted([
        _wu("doomed"),                                     # rejected in-cycle: deleted slug
        {"say": "asking first", "kind": "ask_user", "mode": "blocking",
         "request": "recreate:doomed",
         "question": "Recreate the deleted util 'doomed'? The workflow needs it.",
         "default": "skip the util"},
        _wu("doomed"),                                     # unblocked by the answered yes
        finish(),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    t.join()
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    schema_errors = [e for e in events if e["type"] == "error"
                     and e["payload"].get("where") == "schema"]
    assert any("DELETED" in e["payload"]["message"] for e in schema_errors)
    # the first write_util never became a turn: exactly ONE write_util observation
    wu_obs = [e for e in events if e["type"] == "observation"
              and e["payload"].get("kind") == "write_util"]
    assert len(wu_obs) == 1 and wu_obs[0]["payload"].get("selftest_ok") is True
    assert library.exists(server.libraries_home, "doomed")


def test_seed_sync_never_resurrects_deleted(tmp_path, monkeypatch):
    """The boot seed-sync obeys the same rule: a user-deleted seed util stays deleted."""
    fake_repo = tmp_path / "repo"
    seed = fake_repo / "util-seed" / "utils" / "doomed"
    seed.mkdir(parents=True)
    (seed / "main.py").write_text(UTIL_BODY, encoding="utf-8")
    monkeypatch.setattr(seed_sync, "repo_root", lambda: fake_repo)
    home = tmp_path / "library"
    library.ensure_library(home)
    libgit.commit(home, "init", routines_home=None)

    assert seed_sync.sync_seed_utils(home, routines_home=tmp_path) == 1            # lands like any new seed
    shutil.rmtree(library.util_dir(home, "doomed"))
    libgit.commit(home, "delete util doomed via web", routines_home=None)
    assert seed_sync.sync_seed_utils(home, routines_home=tmp_path) == 0            # never resurrected
    assert not library.exists(home, "doomed")


def test_write_util_path_validation():
    """`path` is a third, byte-faithful content source, and stands alone."""
    from rsched.engine.actions.validate import validate_action

    base = {"say": "s", "kind": "write_util", "name": "from-file"}
    assert validate_action({**base, "path": "state/draft.py"}) == []
    assert any("ALONE" in p for p in
               validate_action({**base, "path": "d.py", "content": "x"}))
    assert any("ALONE" in p for p in
               validate_action({**base, "path": "d.py", "anchor": "a"}))
    assert any("'path'" in p for p in validate_action(dict(base)))


def _path_loop(d, server):
    from rsched.config import load_routine
    from rsched.permissions.grantpolicy import GrantPolicy

    # A REAL context over the routine on disk (F1063), with a real GrantPolicy whose `confirm`
    # dial answers `needs_confirm` — `never` is this test's subject: the write is not asked about.
    cfg, _ = load_routine(d)
    ctx = make_ctx(d.parent, slug=cfg.slug, routine_dir=d, server=server,
                   grants=GrantPolicy(confirm="never"))
    return SimpleNamespace(ctx=ctx)


def test_write_util_path_outside_roots_declines(make_routine):
    """The path source rides the run's OWN read sandbox — no reach outside the roots."""
    from rsched.engine.actions.authoring import handle_write_util
    from scripted_run import scripted_server

    d = make_routine(slug="pathsrc")
    loop = _path_loop(d, scripted_server(d))
    res = handle_write_util(loop, {"kind": "write_util", "name": "sneaky",
                                   "path": "/etc/passwd"}, 0.01)
    assert res.get("read_failed") is True
    assert "outside the allowed roots" in res["reason"]


@needs_uv
def test_write_util_path_installs_exact_bytes(make_routine):
    """The library copy is byte-identical to the source file, and the header and selftest gate
    still ran."""
    from rsched.engine.actions.authoring import handle_write_util
    from scripted_run import scripted_server

    d = make_routine(slug="pathsrc2")
    server = scripted_server(d)
    (d / "state").mkdir(exist_ok=True)
    (d / "state" / "draft-util.py").write_text(UTIL_BODY, encoding="utf-8")
    loop = _path_loop(d, server)
    res = handle_write_util(loop, {"kind": "write_util", "name": "from-file",
                                   "path": "state/draft-util.py"}, 0.01)
    assert res.get("selftest_ok") is True, res
    assert library.read_util(server.libraries_home, "from-file") == UTIL_BODY


def test_a_path_outside_the_readable_roots_is_named_not_reported_as_a_failed_selftest(tmp_path):
    with pytest.raises(PermissionError) as exc:
        resolve_rel(tmp_path / "routine", "/elsewhere/doc_main.py", [tmp_path / "work"])
    text = format_observation({"kind": "write_util", "name": "doc", "read_failed": True,
                               "reason": str(exc.value)})
    assert "selftest FAILED" not in text
    assert "could not be read" in text and "/elsewhere/doc_main.py" in text
    assert "outside the allowed roots" in text, "the refusal's own reason must reach the run"
    assert "own directory" in text and "`content`" in text, "and the way through"


def test_an_engine_refusal_is_not_worded_as_the_user_declining():
    reason = "child runs cannot create/revise utils — use existing ones"
    text = format_observation({"kind": "write_util", "name": "doc", "declined": True,
                               "reason": reason})
    assert "REFUSED" in text and reason in text
    assert "by the user" not in text
    user = format_observation({"kind": "write_util", "name": "doc", "declined": True})
    assert "DECLINED by the user" in user


def test_the_path_form_still_reads_a_file_inside_the_routine(tmp_path: Path):
    routine = tmp_path / "routine"
    (routine / "state").mkdir(parents=True)
    (routine / "state" / "u.py").write_text("print(1)\n", encoding="utf-8")
    assert resolve_rel(routine, "state/u.py").read_text(encoding="utf-8") == "print(1)\n"
