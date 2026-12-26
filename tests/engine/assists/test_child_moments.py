"""The two ends of a child run's life a rule can comment on: `spawn`, the stored name of the moment a
child was just started, and `child-exit`, its hand-back. Each fires at the boundary that delivers the
child's row to its parent, as an appended note, once per run however many children there are."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from assist_builders import declared, moment_loop
from rsched.engine.assists import assist
from rsched.engine.assists.predicates import child_fell_short, spawned_a_thin_brief
from rsched.engine.loop import feeds

RULE = "evidence-discipline"

GOOD_BRIEF = (
    "Build item F999 in the worktree /srv/git/routine-scheduler/.audit-wt/F999. "
    "Read the codebase map at /srv/git/routine-scheduler/.codemap/index.md first, "
    "then src/rsched/web/fleet/api_items.py at the lines it names. Add the field the row is missing, "
    "a test in the same change proven red first, and sweep the docs that describe the route. "
    "Hand back artifacts/F999.md naming every file you changed and the verdict of your last "
    "unnarrowed gate run. Do not bump the version and do not commit."
)


def _start(brief: str, n: int = 1) -> dict:
    return {"mode": "parallel", "n": n, "label": f"child{n}", "workflow": "general-task",
            "brief": brief}


def _exit(status: str, n: int = 1) -> dict:
    return {"mode": "parallel", "n": n, "label": f"child{n}", "workflow": "general-task",
            "status": status, "turns": 7, "summary": "did half of it"}


#: Each moment: who fires it, its predicate, a row that calls for the line and one that does not.
MOMENTS = {"spawn": (assist.at_spawn, "thin-child-brief", _start("continue the analysis"),
                     _start(GOOD_BRIEF)),
           "child-exit": (assist.at_child_exit, "child-fell-short", _exit("failed"), _exit("ok"))}
both_ends = pytest.mark.parametrize(("fire", "predicate", "short", "fine"), MOMENTS.values(),
                                    ids=MOMENTS)


def _child(n: int, brief: str):
    return SimpleNamespace(mode="parallel", n=n, label=f"child{n}", workflow="general-task",
                           announced_start=False, loop=SimpleNamespace(instruction=brief))


def _parent(tmp_path, *children, assists=()):
    """A parent at a turn boundary, with these children just started."""
    loop = moment_loop(tmp_path, *assists)
    loop.children = SimpleNamespace(children={c.n: c for c in children})
    return loop


@pytest.mark.parametrize(("status", "expected"), [("ok", False), ("partial", True),
                                                  ("failed", True), ("OK", False), ("", False)])
def test_only_a_child_that_did_not_end_ok_fell_short(status, expected):
    """A missing status is an absence and not a shortfall."""
    assert child_fell_short(SimpleNamespace(child=_exit(status))) is expected


@pytest.mark.parametrize(("brief", "expected"), [
    ("continue the analysis", True),                       # too short to stand alone
    ("fix the test", True),
    ("x" * 600, True),                                     # long, but names nothing to open
    (GOOD_BRIEF, False),                                   # paths, task, hand-back
    ("", False),                                           # nothing to judge
])
def test_a_brief_that_cannot_stand_alone_is_thin(brief, expected):
    """Two ways to be thin, read off the brief alone: too short to carry a task, or long and
    naming nothing the child can open. An empty brief is an absence."""
    assert spawned_a_thin_brief(SimpleNamespace(child=_start(brief))) is expected


@pytest.mark.parametrize("row", [None, "partial", "fix the test"])
def test_neither_check_fires_without_a_child_row(row):
    """Declared at a wrong moment the same check is a lint error, never a mystery fire."""
    assert child_fell_short(SimpleNamespace(child=row)) is False
    assert spawned_a_thin_brief(SimpleNamespace(child=row)) is False


def test_neither_end_of_a_childs_life_reads_as_the_other():
    """One field carries both rows: a start row has no status and an exit row has no brief."""
    assert spawned_a_thin_brief(SimpleNamespace(child=_exit("partial"))) is False
    assert child_fell_short(SimpleNamespace(child=_start("fix it"))) is False


@both_ends
def test_the_rules_line_reaches_the_parent_as_one_note(tmp_path, fire, predicate, short, fine):
    """Recorded and appended from the same words, under the assist's own key, which is what a
    resumed leg rebuilds its once-per-run guard from; a row that needs no comment gets none, and
    three more children do not repeat it."""
    declaration = declared(RULE, predicate, "read the brief back")
    loop = moment_loop(tmp_path, declaration)
    fire(loop, fine)
    assert (loop.events, loop.messages) == ([], [])
    for n in range(1, 5):
        fire(loop, {**short, "n": n})
    [(kind, note)] = loop.events
    assert kind == "user_injection" and note["assists"] == [declaration.key]
    assert RULE in note["text"] and "read the brief back" in note["text"]
    [message] = loop.messages
    assert message["content"].startswith("ENGINE NOTE:") and note["text"] in message["content"]


@both_ends
def test_a_run_whose_rules_declare_nothing_is_told_nothing(tmp_path, fire, predicate, short, fine):
    """The row itself is already in the prompt; a second copy of it would be noise."""
    loop = moment_loop(tmp_path)
    fire(loop, short)
    assert (loop.events, loop.messages) == ([], [])


def test_every_started_child_reaches_the_moment_once_however_many_boundaries_pass(
        tmp_path, monkeypatch):
    """The boundary runs on every turn while children run: each is announced at the first one
    after it started, with its own brief."""
    fired: list[tuple] = []
    monkeypatch.setattr(feeds.assist, "at_spawn",
                        lambda _loop, row: fired.append((row["n"], row["brief"])))
    loop = _parent(tmp_path, *(_child(n, f"fix test {n}") for n in (1, 2, 3)))
    for _ in range(3):
        feeds.announce_started_children(loop)
    assert fired == [(1, "fix test 1"), (2, "fix test 2"), (3, "fix test 3")]


def test_a_batch_of_thin_briefs_costs_the_parent_one_line(tmp_path):
    """Through the real boundary: three children started in one reply, one note; and with no rule
    at this moment the boundary is silent."""
    children = [_child(n, "fix the test") for n in (1, 2, 3)]
    loop = _parent(tmp_path, *children,
                   assists=[declared(RULE, "thin-child-brief", "read the brief back")])
    feeds.announce_started_children(loop)
    assert [kind for kind, _ in loop.events] == ["user_injection"]
    silent = _parent(tmp_path, _child(1, "fix the test"))
    feeds.announce_started_children(silent)
    assert (silent.events, silent.messages) == ([], [])
