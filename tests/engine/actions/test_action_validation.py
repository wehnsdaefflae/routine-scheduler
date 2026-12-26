"""Which actions both layers accept and which they refuse, field by field: the JSON schema, the
per-kind semantic rules, and the normalizer that strips a reply down to its kind's fields."""

import json

import jsonschema
import pytest

from action_parse import parse_both_layers
from rsched.core.actionkinds import KINDS
from rsched.core.schema_guard import SchemaViolation, extract_json, retry_message
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.validate import validate_action


def test_the_timeout_ceiling_is_1800_seconds():
    """A long job, a whole test suite, may ask for up to 1800 seconds and not one more."""
    v = jsonschema.Draft202012Validator(ACTION_SCHEMA)
    v.validate({"say": "s", "kind": "util", "name": "pytest-run", "timeout_s": 1800})
    v.validate({"say": "s", "kind": "util", "name": "pytest-run", "timeout_s": 900})
    with pytest.raises(jsonschema.ValidationError):
        v.validate({"say": "s", "kind": "util", "name": "pytest-run", "timeout_s": 1801})


@pytest.mark.parametrize(
    "action",
    [
        {"say": "s", "kind": "util", "name": "websearch", "args": ["q", "--json"]},
        # the same call, spelled as the kind — both layers see the REWRITTEN action
        {"say": "s", "kind": "websearch", "args": ["three distinctive terms"]},
        {"say": "s", "kind": "code_search", "args": ["needs_you|id_problem", "src/"]},
        {"say": "s", "kind": "write_util", "name": "my-util", "content": "# script"},
        {"say": "s", "kind": "remove_util", "name": "obsolete-util"},
        {"say": "s", "kind": "list_models"},
        {"say": "s", "kind": "read_file", "path": "LEDGER.md", "max_lines": 40},
        {"say": "s", "kind": "view_image", "path": "attachments/shot.png", "prompt": "what is shown"},
        {"say": "s", "kind": "write_file", "path": "state/x.json", "content": "{}", "append": False},
        {"say": "s", "kind": "edit_file", "path": "x.md", "anchor": "old", "replacement": "new"},
        {"say": "s", "kind": "memory_read", "name": "portal-quirks"},
        {"say": "s", "kind": "memory_write", "name": "portal-quirks", "content": "# note",
         "about": "per-portal gotchas — read before scanning"},
        {"say": "s", "kind": "read_rule", "name": "evidence-discipline"},
        {"say": "s", "kind": "write_rule", "name": "evidence-discipline", "anchor": "o", "replacement": "n"},
        {"say": "s", "kind": "script", "name": "poll-inbox", "args": ["--json"]},
        {"say": "s", "kind": "shell", "command": "git log --oneline -5", "timeout_s": 60,
         "path": "state"},
        {"say": "s", "kind": "child", "prompt": "do x", "label": "research", "workflow": "general-task"},
        {"say": "s", "kind": "detach", "prompt": "scrape it", "label": "scrape", "workflow": "general-task"},
        {"say": "s", "kind": "schedule_run", "target": "r", "fire_at": "+3d", "reason": "x"},
        {"say": "s", "kind": "create_routine", "target": "arxiv-reading-list",
         "name": "Arxiv reading list", "prompt": "collect new AI papers", "workflow": "general-task"},
        {"say": "s", "kind": "manage_lane", "verb": "create", "name": "Morning jobs",
         "members": ["weight-coach", "news-digest"], "on_failure": "continue"},
        {"say": "s", "kind": "job", "verb": "checkpoint", "id": "fieldsurvey",
         "outcome": "advanced", "summary": "AP 3.4 revised", "accounting": ["d1 met: x"]},
        {"say": "s", "kind": "goal", "verb": "add",
         "goals": [{"text": "the Q3 table matches the ledger", "quote": "fix the Q3"}]},
        {"say": "s", "kind": "children"},
        {"say": "s", "kind": "kill", "n": 2},
        {"say": "s", "kind": "wait", "all": True, "timeout_s": 120},
        {"say": "s", "kind": "ask_user", "mode": "blocking", "options": ["a", "b"],
         "question": "q? I recommend a — b costs a rerun."},
        {"say": "s", "kind": "report", "title": "schedule_run ate my args",
         "detail": "called X, got Y, expected Z", "target": "self-audit", "answers": "R3"},
        {"say": "s", "kind": "delete", "path": "state/stale-cache/", "recursive": True},
        {"say": "s", "kind": "move", "src": "artifacts/draft.md", "dst": "state/final/draft.md"},
        {"say": "s", "kind": "mkdir", "path": "state/weekly-digests", "parents": True},
        {"say": "the three sources are unchanged since the marker", "kind": "do_nothing"},
        {"say": "s", "kind": "finish", "status": "ok", "summary": "done"},
    ],
    ids=KINDS,
)
def test_valid_actions_pass_both_layers(action):
    assert parse_both_layers(json.dumps(action)) == action


@pytest.mark.parametrize(
    ("action", "fragment"),
    [
        ({"say": "s", "kind": "util"}, "name"),
        ({"say": "s", "kind": "util", "name": "   "}, "name"),
        # a task turn is held to its own verbs and the fields each needs
        ({"say": "s", "kind": "job", "verb": "run"}, "one of ['list'"),
        ({"say": "s", "kind": "job", "verb": "checkpoint", "id": "x"}, "outcome"),
        ({"say": "s", "kind": "job", "verb": "checkpoint", "id": "x", "outcome": "advanced"},
         "summary"),
        ({"say": "s", "kind": "job", "verb": "create", "id": "x", "title": "t"}, "brief"),
        ({"say": "s", "kind": "job", "verb": "open", "id": "Not A Slug"}, "kebab-case"),
        ({"say": "s", "kind": "job", "verb": "update", "id": "x", "wake": "soon"}, "YYYY-MM-DD"),
        ({"say": "s", "kind": "job", "verb": "open", "summary": "s"}, "checkpoint only"),
        ({"say": "s", "kind": "write_util", "name": "x"}, "content"),
        ({"say": "s", "kind": "shell"}, "command"),
        ({"say": "s", "kind": "shell", "command": "ls", "name": "shell"}, "do not belong"),
        ({"say": "s", "kind": "write_file", "path": "x"}, "content"),
        ({"say": "s", "kind": "finish", "status": "ok"}, "summary"),
        ({"say": "s", "kind": "ask_user", "question": "q?", "args": ["ls"]}, "do not belong"),
        ({"say": "s", "kind": "child", "prompt": "p", "path": "x"}, "do not belong"),
        # .memory/ is fenced off from the generic file actions …
        ({"say": "s", "kind": "read_file", "path": ".memory/INDEX.md"}, "memory_read"),
        ({"say": "s", "kind": "write_file", "path": "./.memory/x.md", "content": "y"}, "memory_write"),
        # … and the memory actions enforce topic slugs and the reserved index (a note's size is
        # advice, never a refusal — engine/memory/notebook.py)
        ({"say": "s", "kind": "memory_read", "name": "Not A Slug"}, "kebab-case"),
        ({"say": "s", "kind": "memory_write", "name": "index", "content": "x", "about": "a"}, "reserved"),
        ({"say": "s", "kind": "memory_write", "name": "t", "content": "x"}, "about"),
        ({"say": "s", "kind": "memory_write", "name": "t", "about": "a"}, "content"),
    ],
)
def test_semantic_violations(action, fragment):
    problems = validate_action(action)
    assert problems and any(fragment in p for p in problems)


def test_memory_write_delete_needs_no_content():
    assert validate_action({"say": "s", "kind": "memory_write", "name": "t", "delete": True}) == []
    # state/ paths stay open to the generic file actions
    assert validate_action({"say": "s", "kind": "read_file", "path": "state/memory-notes.md"}) == []


def test_schema_layer_rejects_unknown_kind_and_extra_props():
    with pytest.raises(SchemaViolation):
        parse_both_layers(json.dumps({"say": "s", "kind": "dance"}))
    with pytest.raises(SchemaViolation):
        parse_both_layers(json.dumps({"say": "s", "kind": "util", "name": "ls",
                                       "extra": 1}))


def test_validate_action_enforces_workflow_allowlist():
    """A workflow's `tools:` allowlist narrows the action vocabulary; the error names the
    permitted kinds and `finish` is always allowed."""
    allowed = {"ask_user", "read_file", "write_file", "finish"}
    disallowed = {"say": "s", "kind": "util", "name": "websearch"}
    problems = validate_action(disallowed, allowed_kinds=allowed)
    assert len(problems) == 1 and "not available" in problems[0]
    for kind in sorted(allowed):
        assert kind in problems[0]                    # actionable: the allowed set is spelled out
    fin = {"say": "s", "kind": "finish", "status": "ok", "summary": "d"}
    assert validate_action(fin, allowed_kinds={"read_file"}) == []   # finish always permitted
    assert validate_action(disallowed) == []                          # None → unrestricted
    ok = {"say": "s", "kind": "read_file", "path": "LEDGER.md"}
    assert validate_action(ok, allowed_kinds=allowed) == []


def test_extract_json_tolerates_fences_and_prose():
    inner = {"say": "s", "kind": "finish", "status": "ok", "summary": "d"}
    fenced = f"Sure! Here is the action:\n```json\n{json.dumps(inner)}\n```\nHope that helps."
    assert extract_json(fenced) == inner
    prosed = f"I will finish now. {json.dumps(inner)} That is all."
    assert extract_json(prosed) == inner
    nested = json.dumps({"say": "uses {braces} inside", "kind": "util", "name": "echo"})
    assert extract_json("prefix " + nested) == json.loads(nested)


def test_extract_json_failure_and_retry_message():
    with pytest.raises(SchemaViolation) as exc:
        extract_json("no json here at all")
    msg = retry_message(exc.value.problems)
    assert "ONLY one JSON object" in msg and "parseable" in msg


def test_normalize_action_strips_grammar_padding():
    from rsched.engine.actions.validate import normalize_action

    padded = {"say": "s", "kind": "child", "prompt": "do x", "label": "",
              "n": None, "all": False, "question": "", "options": [],
              "response_schema": {}, "append": False}
    cleaned = normalize_action(padded)
    assert cleaned == {"say": "s", "kind": "child", "prompt": "do x"}
    assert validate_action(cleaned) == []
    # required fields are never dropped, even when empty — the validator must see them
    missing = normalize_action({"say": "s", "kind": "write_file", "path": "f", "content": ""})
    assert "content" in missing and validate_action(missing)
    # meaningful values survive
    keep = normalize_action({"say": "s", "kind": "wait", "all": True, "timeout_s": 60})
    assert keep["all"] is True and keep["timeout_s"] == 60
    # a stray narration key folds into say and does not trip additionalProperties
    strayed = normalize_action({"kind": "util", "name": "list", "thought": "let me look"})
    assert strayed == {"say": "let me look", "kind": "util", "name": "list"}
    assert validate_action(strayed) == []
    # tool-call envelope unwraps to a flat action
    wrapped = normalize_action({"tool_name": "util", "parameters": {"say": "s", "name": "list"}})
    assert wrapped["kind"] == "util" and wrapped["name"] == "list"
    # an {"action": …} wrapper around a COMPLETE action is just unwrapped: its own `name` is
    # not a tool name, so a util called like a kind stays a util call
    boxed = normalize_action({"action": {"say": "s", "kind": "util", "name": "report",
                                         "args": ["--week"]}})
    assert boxed == {"say": "s", "kind": "util", "name": "report", "args": ["--week"]}
    # …while a wrapper whose inner object has no kind is still read as an envelope
    assert normalize_action({"action": {"name": "finish", "say": "s", "status": "ok",
                                        "summary": "x"}})["kind"] == "finish"


def test_write_util_content_must_be_string():
    from rsched.engine.actions.validate import validate_action
    bad = {"say": "s", "kind": "write_util", "name": "x", "content": {"not": "a script"}}
    assert any("one string" in p for p in validate_action(bad))
    ok = {"say": "s", "kind": "write_file", "path": "p.json", "content": {"fine": True}}
    assert validate_action(ok) == []


def test_normalize_drops_nonempty_strays_when_complete():
    """glm's second failure shape: a complete write_file plus a non-empty foreign field.
    Strays are dropped when required fields are present — and kept when they're not, so
    the retry error still names them."""
    from rsched.engine.actions.validate import normalize_action, validate_action
    complete = {"say": "s", "kind": "write_file", "path": "state/phase.json",
                "content": {"phase": "gather"}, "status": "ok", "workflow": "self-audit"}
    out = normalize_action(dict(complete))
    assert "status" not in out and "workflow" not in out
    assert validate_action(out) == []
    incomplete = {"say": "s", "kind": "write_file", "path": "p", "status": "ok"}
    out2 = normalize_action(dict(incomplete))
    assert "status" in out2                     # kept: the error must name it
    problems = validate_action(out2)
    assert any("content" in p for p in problems) and any("status" in p for p in problems)


def test_write_util_name_must_be_slug():
    """The name becomes a directory under the library — path shapes are rejected in the
    schema cycle (the engine-side traversal guard)."""
    for bad in ("../../evil", "a/b", "UPPER", "dots.py"):
        problems = validate_action({"say": "s", "kind": "write_util",
                                    "name": bad, "content": "# x"})
        assert any("kebab-case" in p for p in problems), bad
    assert validate_action({"say": "s", "kind": "write_util",
                            "name": "good-name", "content": "# x"}) == []


def test_write_util_edit_mode_validation():
    """`anchor` and `replacement` edit an existing util in place, the alternative to sending the
    whole `content` again; one of the two is required, never both."""
    base = {"say": "s", "kind": "write_util", "name": "big-util"}
    assert validate_action({**base, "anchor": "old line", "replacement": "new line"}) == []
    assert validate_action({**base, "anchor": "old line", "replacement": "", "all": True}) == []
    assert any("content" in p for p in validate_action(base))            # neither given
    assert any("not both" in p
               for p in validate_action({**base, "content": "# x", "anchor": "old"}))
    # a non-string replacement never reaches the semantic layer: the schema refuses it first
    with pytest.raises(SchemaViolation, match="replacement"):
        parse_both_layers(json.dumps({**base, "anchor": "a", "replacement": 3}))


def test_finish_reply_to_field():
    """A conversation's reply may target an earlier message through `reply_to`: it passes both
    schema layers on a finish, and on any other kind it is a foreign field and dropped."""
    from rsched.engine.actions.validate import normalize_action, validate_action
    fin = {"say": "s", "kind": "finish", "status": "ok", "summary": "done",
           "reply_to": "your earlier question about the deploy target"}
    assert parse_both_layers(json.dumps(fin)) == fin          # passes schema + semantic layers
    assert normalize_action(dict(fin))["reply_to"] == fin["reply_to"]   # kept on finish
    # a non-finish kind never carries reply_to — normalize drops the foreign field
    other = {"say": "s", "kind": "write_file", "path": "p.json", "content": {"x": 1},
             "reply_to": "nope"}
    assert "reply_to" not in normalize_action(dict(other))
    assert validate_action(normalize_action(dict(other))) == []


def _problems(say: str, **extra) -> list[str]:
    return validate_action({"say": say, "kind": "read_file", "path": "state/notes.md", **extra})


def test_a_note_tag_in_say_is_corrected_not_published():
    out = _problems("looking at the plan <note>the gate lock is held by a sibling</note>")
    assert len(out) == 1, out
    assert "`note` field" in out[0]
    assert "published verbatim" in out[0]


def test_each_side_field_is_caught_by_name():
    for field in ("note", "remind", "remind_feedback"):
        out = _problems(f"narration <{field}>text</{field}>")
        assert out and f"<{field}>" in out[0], (field, out)


def test_a_tag_with_attributes_is_still_the_mistake():
    assert _problems('checking <note kind="finding">x</note>')


def test_prose_about_a_note_tag_is_not_the_mistake():
    """The engine's own documentation names these tags; so may a run's narration."""
    for say in ("the docs say a <note> tag inside say is published verbatim — avoid it",
                "my note field carries it instead",
                "closing </note> appeared in the fetched page",
                "reading notes.md for the tail"):
        assert _problems(say) == [], say


def test_a_clean_action_is_untouched():
    assert _problems("reading the plan") == []
