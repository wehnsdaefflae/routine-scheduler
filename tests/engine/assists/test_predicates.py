"""The checks that read what the engine already keeps: a denial, the run's own turn records, open
questions, reports owed, a repository's state, and the words a person wrote."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from helpers import seed_reports
from rsched.engine.assists import predicates
from rsched.engine.assists.predicates import (
    PREDICATES,
    Situation,
    capability_denied,
    rendered_output_unseen,
)
from rsched.engine.assists.state import AssistState
from rsched.engine.context.compaction import maybe_compact, turn_record
from rsched.engine.observations.outcome import is_failure
from rsched.messages.reports.threads import still_owed
from rsched.permissions.grantpolicy import REQUEST_ROUTE_MARK

COMPLAINTS = ["do you even send out applications?",
              "work on your skills… you need to get better",
              "0 wins across 17 sends",
              "zero interviews so far",
              "keine Antworten bisher — bringt nichts"]
ORDINARY = ["please send the mail to Anna", "good work, thanks", "no need to ask me",
            "spend considerably more time on self-healing"]
PAGE = {"kind": "write_file", "path": "site/index.html"}
CLIP = {"kind": "write_file", "path": "out/clip.mp4"}


def _after(*actions):
    """The situation at the finish of a run that took these actions."""
    records = [turn_record(n, a) for n, a in enumerate(actions, 1)]
    return Situation(loop=SimpleNamespace(ctx=None, turn_records=records))


@pytest.mark.parametrize(("obs", "failed"), [
    ({"kind": "util", "exit": 2}, True), ({"kind": "read_file", "error": "no such file"}, True),
    ({"kind": "util", "missing": True}, True), ({"kind": "finish", "rejected": True}, True),
    ({"kind": "util", "declined_secrets": ["X"]}, True),
    ({"kind": "write_rule", "lint_ok": False}, True),
    ({"kind": "read_file", "files": [{"path": "a"}, {"path": "b", "error": "gone"}]}, True),
    ({"kind": "util", "exit": 0}, False), ({"kind": "write_file", "bytes": 10}, False),
    ({"kind": "read_file", "files": [{"path": "a"}]}, False),
    ({"kind": "write_rule", "problems": []}, False),
])
def test_a_failed_observation_is_known_in_every_spelling(obs, failed):
    """The kinds spell failure differently, and a working call must not read as one."""
    assert is_failure(obs) is failed


def _situation(*, turn, denied, action, obs=None):
    ctx = SimpleNamespace(turn=turn, last_denial_turn=denied)
    return Situation(loop=SimpleNamespace(ctx=ctx), action=action, obs=obs or {})


@pytest.mark.parametrize(("situation", "fires"), [
    (_situation(turn=4, denied=4, action={"kind": "shell", "command": "curl x"}), True),
    (_situation(turn=4, denied=4, action={"kind": "ask_user", "request": "util:x",
                                          "question": "q"}), False),      # already requesting it
    (_situation(turn=5, denied=4, action={"kind": "shell", "command": "ls"}), False),
    (_situation(turn=5, denied=4, action={"kind": "write_file", "path": "/x"},       # refused AT
                obs={"error": f"outside the roots. {REQUEST_ROUTE_MARK} x"}), True),  # execution
], ids=["routed-around", "requested", "a-later-turn", "refused-at-execution"])
def test_a_denied_call_the_run_routed_around_is_named(situation, fires):
    """A denial is a request to make, not a wall to engineer around, so the line belongs on the
    action the run chose instead."""
    assert capability_denied(situation) is fires


@pytest.mark.parametrize("path", [
    "site/index.html", "out/clip.mp4", "out/loop.gif", "out/scene.webm", "out/take.mov",
    "out/sprite.apng", "out/anim.webp"])
def test_a_rendered_file_nobody_looked_at_is_flagged(path):
    """A page or a moving image is judged by looking at it, whatever wrote it."""
    assert rendered_output_unseen(_after({"kind": "write_file", "path": path}))


@pytest.mark.parametrize(("written", "then", "unseen"), [
    (PAGE, {"kind": "view_image", "path": "shot.png"}, False),
    (PAGE, {"kind": "util", "name": "browser-session"}, False),
    (CLIP, {"kind": "view_image", "path": "out/clip.mp4"}, False),
    (CLIP, {"kind": "util", "name": "video-extract"}, False),
    (CLIP, {"kind": "util", "name": "pytest-run"}, True),
    (CLIP, {"kind": "write_file", "path": "render.py"}, True),
    ({"kind": "write_file", "path": "notes.md"}, {"kind": "read_file", "path": "a"}, False)])
def test_only_a_look_at_the_render_clears_the_flag(written, then, unseen):
    """Producing the artefact is not judging it, and prose needs no look."""
    assert rendered_output_unseen(_after(written, then)) is unseen


def test_a_long_path_keeps_the_extension_its_predicates_read():
    """A turn record keeps the whole path, so a page written deep in a tree still has its
    extension when the check reads it; the digest that renders the record does its own
    cutting."""
    deep = "artifacts/reports/2026-10-01-weekly-review-of-the-whole-fleet/sections/summary.html"
    assert len(deep) > 80
    record = turn_record(4, {"kind": "write_file", "path": deep, "say": "publish"})
    loop = SimpleNamespace(ctx=None, turn_records=[record])
    assert rendered_output_unseen(Situation(loop=loop))

    # …while the digest line that renders the same record stays as wide as it always was
    filler = [{"role": "user", "content": "x" * 400} for _ in range(40)]
    records = [turn_record(n, {"kind": "write_file", "path": deep}) for n in range(1, 30)]
    compacted, info = maybe_compact(filler, records, cap_tokens=1)
    assert info is not None
    digest = next(m["content"] for m in compacted if "CONTEXT COMPACTED" in m["content"])
    assert json.dumps(deep[:80]) in digest and deep not in digest


def test_open_questions_pile_up_from_the_third():
    """The run already counts the questions it deferred."""
    fires = PREDICATES["asks-piling-up"].check
    ctx = SimpleNamespace(asks_deferred=2)
    assert fires(Situation(loop=SimpleNamespace(ctx=ctx))) is False
    ctx.asks_deferred = 3
    assert fires(Situation(loop=SimpleNamespace(ctx=ctx))) is True


def test_a_report_handed_to_the_run_is_owed_until_something_closes_it(tmp_path):
    """The run's own list learns only of the replies it files itself, so the store is asked
    whether anything else closed the thread since."""
    owes = PREDICATES["unclosed-delivered-report"].check
    ctx = SimpleNamespace(server=SimpleNamespace(routines_home=tmp_path), reports_open=[])
    situation = Situation(loop=SimpleNamespace(ctx=ctx))
    seed_reports(tmp_path, [{"id": "R42", "routine": "a", "target": "b"}])
    assert owes(situation) is False
    ctx.reports_open = ["R42"]
    assert owes(situation) is True
    seed_reports(tmp_path, [{"id": "R43", "routine": "c", "settles": ["R42"]}])
    assert owes(situation) is False


def test_a_report_answered_elsewhere_is_no_longer_owed(tmp_path):
    """Every way a thread closes takes a report off the list: an answer, its own `closes`, a
    replacement, a settlement, and an id the store never held."""
    rows = [{"id": "R1"}, {"id": "R2"}, {"id": "R3"}, {"id": "R4", "closes": True},
            {"id": "R5", "superseded": {"by": "R9"}},
            {"id": "R6", "answers": "R1", "closes": True},
            {"id": "R7", "settles": ["r2"]}]
    assert still_owed(rows, ["R1", "R2", "R3", "R4", "R5", "R404"]) == ["R3"]


def test_a_clean_repo_is_its_own_undo_point(tmp_path):
    """A tree clean at HEAD can be restored, so holding a write there would teach the run to
    click past the one hold guarding an irreversible one. A tree git cannot read counts as
    unsaved."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (repo / "a.txt").write_text("a", encoding="utf-8")
    subprocess.run([*git, "add", "a.txt"], check=True)
    subprocess.run([*git, "commit", "-qm", "a"], check=True)
    assert not predicates._dirty(repo)
    (repo / "a.txt").write_text("b", encoding="utf-8")
    assert predicates._dirty(repo)
    assert predicates._dirty(tmp_path / "not-a-repo")                  # unreadable reads as dirty


@pytest.mark.parametrize(("text", "questioned"),
                         [(t, True) for t in COMPLAINTS] + [(t, False) for t in ORDINARY])
def test_words_that_question_the_results_are_told_from_an_ordinary_instruction(text, questioned):
    """Real messages of both sorts, in both languages the vocabulary covers."""
    assert bool(predicates.questions_results(text)) is questioned


def test_each_message_is_read_once_including_the_ones_boot_delivered(tmp_path, monkeypatch):
    """The first look reads what boot delivered; a later one reads only what was said since, and
    opens the transcript only when somebody spoke."""
    texts, reads = ["do you even send out applications?"], []
    monkeypatch.setattr("rsched.engine.goals.goals.transcript_events",
                        lambda run_dir: reads.append(run_dir) or [])
    monkeypatch.setattr("rsched.engine.goals.personwords.person_texts",
                        lambda events, brief="": list(texts))
    ctx = SimpleNamespace(user_replies=1, run_dir=tmp_path, brief="")
    s = SimpleNamespace(ctx=ctx, loop=SimpleNamespace(assists=AssistState()))
    assert predicates.outcome_questioned(s)          # boot's message, at the first look
    assert not predicates.outcome_questioned(s)      # nobody spoke since: no reread
    assert len(reads) == 1
    ctx.user_replies, texts[:] = 2, [*texts, "thanks, carry on"]
    assert not predicates.outcome_questioned(s)      # the new words are ordinary
    ctx.user_replies, texts[:] = 3, [*texts, texts[0]]
    assert predicates.outcome_questioned(s)          # asked again: these words are new
    assert len(reads) == 3
