"""`canon` must IDENTIFY the action, not just name its kind. `actionschema.canon` is the
documented MATCH TARGET: a consequence reminder's regex, a rule's relevance trigger and the
`wrong_turn_detected` row's `action_line` specimen are all matched against — and shown as — this
one string, so a kind whose identifying field is empty renders as the bare kind and every pattern
tuned to see what the turn ADDRESSED matches nothing. Two kinds hit it in the live fleet, both
because their identity lives in a field `BRIEF_FIELD` does not name: a BATCHED `ask_user` carries
`questions`, not `question` (`brief_value` already stands a batch in through
`schema_questions.batch_brief`, and `canon` did not), and a `memory_read` SEARCH carries `args`,
not `name`. Measured against the live reminder stores, four action-kind patterns could never fire
on those turns: `^ask_user .*domain`, `^ask_user .*config_patch`, the global
`^(ask_user|read_file path=stages/|finish)` and the global `^ask_user (?!.*options=)…`; a turn
refused for passing `name` AND `args` together was filed with `action_line: "memory_read
name=index"`, so the health row contradicted its own refusal message. The alias case is pinned
too, in the other direction: `websearch`/`code_search` carry `args`, but `kindaliases.rewrite`
turns them into `util` actions before any gate sees them, so their rendering is `util:websearch …`
and never a list repr — nobody should "fix" that twice.
"""

from __future__ import annotations

from rsched.engine.actions import kindaliases
from rsched.engine.actions.actionschema import canon


def test_a_batched_ask_user_is_identified_by_its_first_question() -> None:
    line = canon({"kind": "ask_user",
                  "questions": [{"question": "Which domain?"}, {"question": "Which budget?"}]})
    assert line != "ask_user", "a batch rendered as the bare kind matches no `^ask_user ` pattern"
    assert line.startswith("ask_user ")
    assert "Which domain?" in line
    assert "+1 more" in line


def test_a_single_ask_user_still_renders_by_its_question() -> None:
    assert canon({"kind": "ask_user", "question": "Which domain?"}) == (
        "ask_user question=Which domain?")


def test_a_memory_read_search_is_identified_by_its_search_words() -> None:
    line = canon({"kind": "memory_read", "args": ["scratch", "permission"]})
    assert line != "memory_read", "a search as the bare kind matches no `^memory_read ` pattern"
    assert "scratch" in line
    assert "permission" in line


def test_a_memory_read_by_name_is_unchanged() -> None:
    assert canon({"kind": "memory_read", "name": "sandbox-jails"}) == (
        "memory_read name=sandbox-jails")


def test_the_refused_both_fields_form_shows_both() -> None:
    """A `memory_read` carrying `name` AND `args` is refused by the engine, and the specimen has
    to show the `args` the refusal is about or the health row contradicts its own message."""
    line = canon({"kind": "memory_read", "name": "index", "args": ["scratch", "permission"]})
    assert "index" in line
    assert "scratch" in line


def test_a_kind_with_no_identifying_field_at_all_is_still_just_itself() -> None:
    assert canon({"kind": "children"}) == "children"
    assert canon({"kind": "do_nothing"}) == "do_nothing"


def test_an_alias_kind_is_rewritten_before_canon_so_it_never_renders_a_list_repr() -> None:
    for kind, name in kindaliases.ALIAS_KINDS.items():
        rewritten = kindaliases.rewrite({"kind": kind, "args": ["one", "two"]})
        assert canon(rewritten) == f"util:{name} one two"
        assert "[" not in canon(rewritten)
