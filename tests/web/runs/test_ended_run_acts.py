"""An act on an ended run whose routine has no readable config is refused before it changes
anything: nothing would run afterwards, so the run and the inbox stay as they were."""

from __future__ import annotations

import pytest

from rsched.web.files import artifacts
from run_builders import mk_run

TS = "20260710-160000"
RUN = f"/api/runs/broken:{TS}"


@pytest.fixture
def broken(api_client, make_routine):
    """A client and an ended two-turn run whose routine.yaml no longer parses."""
    client, _ = api_client
    routine_dir = make_routine(slug="broken")
    run_dir = mk_run(routine_dir, TS, "failed", transcript=[
        {"type": "header", "run_id": f"broken:{TS}"},
        {"type": "assistant_action", "turn": 1, "payload": {"say": "s", "kind": "util"}},
        {"type": "observation", "turn": 1, "payload": {"kind": "util", "out": "o"}},
        {"type": "assistant_action", "turn": 2, "payload": {"say": "s", "kind": "finish"}},
        {"type": "finish", "payload": {"status": "failed", "summary": "boom"}}])
    (routine_dir / "routine.yaml").write_text("name: [unclosed\n", encoding="utf-8")
    return client, routine_dir, run_dir


def test_a_rewind_that_cannot_resume_cuts_nothing(broken):
    client, _, run_dir = broken
    transcript = run_dir / "transcript.jsonl"
    before = transcript.read_bytes()
    assert client.post(f"{RUN}/rewind", json={"turn": 1}).status_code == 404
    assert transcript.read_bytes() == before


def test_a_converse_that_cannot_resume_files_no_message(broken):
    """The error reads as "not sent", so a message left in the inbox would double on a resend."""
    client, routine_dir, _ = broken
    assert client.post(f"{RUN}/converse", data={"text": "go on"}).status_code == 404
    assert not list((routine_dir / "inbox").glob("msg-*.json"))


def test_a_deliverable_that_vanishes_during_the_listing_is_left_out(tmp_path, monkeypatch):
    """A run rewrites its deliverables while the panel lists them."""
    (tmp_path / "artifacts").mkdir()
    kept, gone = tmp_path / "artifacts" / "kept.md", tmp_path / "artifacts" / "gone.md"
    kept.write_text("x", encoding="utf-8")
    monkeypatch.setattr(type(tmp_path), "rglob", lambda _self, _pattern: iter([gone, kept]))
    monkeypatch.setattr(type(tmp_path), "is_file", lambda _self: True)
    assert [row["name"] for row in artifacts.list_artifacts(tmp_path)] == ["kept.md"]
