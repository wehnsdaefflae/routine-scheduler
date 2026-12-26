"""A rule a run writes that has the engine act is always put to the operator, whatever the
routine's own approval dial says, and the question names every action whole."""

from __future__ import annotations

import pytest

from helpers import server_for, set_capabilities, transcript_events
from request_loops import answer_when_asked
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish

TS = "20260905-190000"
RULE = """---
effect:
  with: the run reads what the check says before it goes on
  without: the run goes on and never learns what the check says
  when: whenever the same call has failed twice
assists:
  - id: look
    moment: observation
    predicate: repeated-failure
    payload: {payload}
    line: read what the check found
{perform}tags: [a, b, c]
---
# rule: look-first — read before you retry

- Read it.
"""
ACTS = RULE.format(payload="action",
                   perform="    perform: {kind: script, name: check, args: [--all, --deep]}\n")
SPEAKS = RULE.format(payload="remind", perform="")


def _write(make_routine, scripted, content, *, answer=None):
    d = make_routine(slug="ruler")
    set_capabilities(d, actions=["write_rule"], rule_confirm="never")
    server = server_for(d)
    waiting = answer_when_asked(d, {"text": answer}) if answer else None
    scripted([{"say": "s", "kind": "write_rule", "name": "look-first", "content": content},
              finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    if waiting:
        waiting.join()
    assert status == "ok"
    asked = [e["payload"]["question"] for e in transcript_events(run_dir)
             if e["type"] == "question"]
    return asked, (server.rules_home / "look-first.md").exists()


@pytest.mark.parametrize(("answer", "landed"), [("approve", True), ("decline", False)])
def test_a_rule_that_acts_is_asked_about_with_the_dial_at_never(make_routine, scripted, answer,
                                                                landed):
    [question], written = _write(make_routine, scripted, ACTS, answer=answer)
    assert "It makes the ENGINE ACT in every run of a routine holding it" in question
    assert "on repeated-failure, `script:check --all --deep`" in question
    assert written is landed


def test_a_rule_that_only_speaks_follows_the_dial(make_routine, scripted):
    assert _write(make_routine, scripted, SPEAKS) == ([], True)
