"""The composed SYSTEM PROMPT and the kickoff: which sections a run gets and in what order, and
the caching contract over the conversation that follows — appended to, never mutated, except the
clean-up of a schema retry's debris."""

from __future__ import annotations

import itertools

from helpers import server_for
from prompt_loops import prompt_ctx
from rsched.engine.loop.runtime import run_routine
from rsched.engine.prompt.composer import build_system_prompt, system_sections
from scripted_endpoint import finish, write_file

TS = "20261105-020000"


def _names(ctx, inbox=(), reports=()) -> list[str]:
    return [name for name, _text in system_sections(ctx, "## Run flow\n1. step", "THE TASK",
                                                    "THE DIGEST", list(inbox),
                                                    report_msgs=list(reports))]


def test_a_routine_s_sections_come_in_one_order_and_carry_what_they_were_given(
        make_routine, tmp_path):
    """The contract first, the state last, and the user's words after everything: the order is
    prompt surface."""
    ctx = prompt_ctx(make_routine, tmp_path)
    assert _names(ctx, ["hello"], ["R1: a report"]) == [
        "harness", "schema", "example", "workflow", "capabilities", "digest", "messages",
        "reports"]
    text = build_system_prompt(ctx, "## Run flow\n1. step", "THE TASK", "THE DIGEST",
                               ["first words", "second words"], report_msgs=["R1: a report"])
    places = [text.index(part) for part in ("## Run flow", "THE DIGEST", "first words",
                                            "second words", "R1: a report")]
    assert places == sorted(places)
    assert "# REPORTS ADDRESSED TO YOU (consume now)\nR1: a report" in text


def test_an_empty_mailbox_adds_no_section(make_routine, tmp_path):
    """A heading with nothing under it reads as a message that was lost."""
    assert _names(prompt_ctx(make_routine, tmp_path)) == [
        "harness", "schema", "example", "workflow", "capabilities", "digest"]


def test_the_instruction_is_in_the_prompt_only_where_it_is_the_task(make_routine, tmp_path):
    """A child run's instruction is its parent's brief and a conversation's is its first message,
    so both carry it. A routine's was compiled into its recipe: repeating the seed would give the
    run two statements of one task (F91)."""
    ctx = prompt_ctx(make_routine, tmp_path)

    def prompt() -> str:
        return build_system_prompt(ctx, "## Run flow", "THE TASK", "digest", [])

    assert "THE TASK" not in prompt() and "instruction" not in _names(ctx)
    ctx.depth = 1
    assert "THE TASK" in prompt() and "instruction" in _names(ctx)
    ctx.depth = 0
    ctx.server.conversations_home = ctx.routine.dir.parent      # HOME makes it a conversation
    assert "THE TASK" in prompt() and "instruction" in _names(ctx)
    ctx.server.conversations_home = tmp_path / "some-other-home"
    assert "THE TASK" not in prompt()


def test_a_fresh_run_s_first_user_message_is_the_kickoff(make_routine, scripted):
    """Read off what the endpoint was SENT. The kickoff bounds the first turn to a step, and it
    does not deny the chaining the harness contract offers."""
    d = make_routine(slug="kickoffchain")
    ep = scripted([write_file("state/a.txt"), finish()])
    assert run_routine(d, server_for(d), run_ts=TS)[0] == "ok"
    system, kickoff = ep.calls[0]["messages"]
    assert system["role"] == "system" and kickoff["role"] == "user"
    text = kickoff["content"]
    assert text.startswith(f"Begin run kickoffchain:{TS}.")
    assert "first actual step" in text and "not a plan" in text
    assert "chain them" in text and "one json action" not in text.lower()


def test_every_turn_s_prompt_begins_with_the_whole_prompt_before_it(make_routine, scripted):
    """The caching contract: what one request sent is, byte for byte, the head of the next, so the
    provider serves it from its cache instead of being sent it again."""
    d = make_routine(slug="prefix")
    ep = scripted([write_file("state/a.txt"), write_file("state/b.txt", content="two"),
                   {"kind": "read_file", "path": "state/a.txt", "say": "Reading it back."},
                   finish()])
    assert run_routine(d, server_for(d), run_ts=TS)[0] == "ok"
    sent = [call["messages"] for call in ep.calls]
    assert len(sent) == 4
    for before, after in itertools.pairwise(sent):
        assert after[:len(before)] == before
        assert len(after) > len(before)


def test_a_schema_retry_s_debris_is_gone_and_the_prefix_before_it_is_not(make_routine, scripted):
    """The rejected reply and its correction are read by the retry alone: the next turn continues
    from the prompt as it stood before them, unchanged."""
    d = make_routine(slug="debris")
    ep = scripted([write_file("state/a.txt"), {"kind": "write_file", "say": "no path"},
                   write_file("state/b.txt"), finish()])
    assert run_routine(d, server_for(d), run_ts=TS)[0] == "ok"
    _first, rejected, retry, after = (call["messages"] for call in ep.calls)
    assert retry[:len(rejected)] == rejected and len(retry) == len(rejected) + 2
    assert after[:len(rejected)] == rejected
    assert retry[-1]["content"] not in [m["content"] for m in after]
