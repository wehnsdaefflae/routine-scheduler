"""A run and its scratch folder: what the run is told, what a file action may do there, and what
is left of the folder after each ending."""

from rsched.core import scratch
from rsched.engine.loop import runtime
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish
from scripted_run import TS, probe, run_scripted, scripted_server


def _read(path) -> dict:
    return {"say": "Reading what the command left.", "kind": "read_file", "path": str(path)}


def test_a_run_is_told_its_scratch_folder_and_a_finished_one_leaves_none(make_routine, scripted):
    """The folder is named before the first command, and a run that is over has nobody left to
    read what it kept there."""
    d, ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [probe(), finish()])
    made = scratch.folder(d, TS)
    system = ep.calls[0]["messages"][0]["content"]
    assert status == "ok"
    assert f"scratch folder, {made} (their $TMPDIR" in system
    assert "are closed to them" in system
    assert not made.exists() and scratch.current() is None


def test_a_file_action_reaches_what_a_command_left_in_the_scratch_folder(make_routine, scripted):
    """The folder lies outside the routine's own directory. A run sent there with its temporary
    files, and then refused when it reads one, would ask a person for a folder it already has."""
    d = make_routine(slug="reader")
    with scratch.entered(d, TS) as made:
        (made / "out.txt").write_text("what the command wrote")
    _d, _ep, status, _run_dir, events = run_scripted(
        lambda **_kw: d, scripted, [_read(made / "out.txt"), probe(), finish()])
    seen = [e["payload"] for e in events if e["type"] == "observation"]
    assert status == "ok" and "what the command wrote" in str(seen[0])


def test_a_run_that_did_not_finish_keeps_its_folder_for_the_leg_that_resumes_it(
        make_routine, scripted):
    d = make_routine(slug="res")
    scripted([probe(), finish(status="failed", summary="could not go on")])
    status, _ = run_routine(d, scripted_server(d), run_ts=TS)
    made = scratch.folder(d, TS)
    assert status == "failed" and made.is_dir()
    (made / "work.txt").write_text("half-done")

    scripted([_read(made / "work.txt"), probe(), finish()])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status == "ok" and not made.exists()
    assert "half-done" in (run_dir / "transcript.jsonl").read_text()


def test_a_conversations_reply_keeps_the_folder_for_the_next_one(make_routine, scripted,
                                                                  monkeypatch):
    monkeypatch.setattr(runtime.runkind, "is_conversation", lambda _ctx: True)
    d, _ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [probe(), finish()])
    assert status == "ok" and scratch.folder(d, TS).is_dir()
