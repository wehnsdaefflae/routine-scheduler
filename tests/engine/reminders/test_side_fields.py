"""The `remind` and `remind_feedback` fields as an action's validation reads them: what the dial
allows, what each op needs, and the limits the schema states."""

from __future__ import annotations

import pytest

from rsched.config.base import DEFAULT_CAPABILITIES, DEFAULT_PERMISSIONS
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.validate import validate_action
from rsched.engine.reminders import fields
from rsched.permissions.capabilities import capabilities_for, floor_capabilities
from rsched.permissions.declarations import read_library_requires
from rsched.permissions.grantpolicy import load_policy
from rsched.reminders.checks import MAX_DESCRIPTION_CHARS, MAX_REGEX_CHARS

REMIND = ACTION_SCHEMA["properties"]["remind"]["properties"]


def _lib_doc(home, slug, requires):
    (home / "permissions").mkdir(parents=True, exist_ok=True)
    (home / "permissions" / f"{slug}.md").write_text(
        f"---\ntags: [a, b, c]\nrequires:\n{requires}\n---\n# permission: {slug} — doc\nbody\n",
        encoding="utf-8")


def test_the_reminders_setting_needs_no_permission(tmp_path):
    """A caution a run leaves itself is ordinary conduct: the dial is a setting the person
    chooses, no permission stands behind it and no permission doc can switch it on."""
    _lib_doc(tmp_path, "reminders", "  reminders: local")
    lib = read_library_requires(tmp_path / "permissions")
    assert "reminders" not in (lib.get("reminders") or {})
    assert capabilities_for([], lib, {"reminders": "global"})["reminders"] == "global"
    assert floor_capabilities([], lib, {"reminders": "global"})["reminders"] == "global"


def test_the_reminder_layer_is_on_by_default(tmp_path):
    """A routine starts with its own store open and the shared one closed: writing there
    takes a raised dial and the user's approval."""
    perms = tmp_path / "permissions"
    perms.mkdir(parents=True)
    lib = read_library_requires(perms)
    caps = floor_capabilities(list(DEFAULT_PERMISSIONS), lib,
                              capabilities_for(list(DEFAULT_PERMISSIONS), lib,
                                               dict(DEFAULT_CAPABILITIES)))
    assert caps["reminders"] == "local"


@pytest.mark.parametrize(("level", "scope", "denied"), [
    ("none", "local", True), ("none", "global", True),
    ("local", "local", False), ("local", "global", True),
    ("global", "local", False), ("global", "global", False),
])
def test_the_write_gate_follows_the_dial(tmp_path, level, scope, denied):
    policy = load_policy(tmp_path, [], {"reminders": level})
    problem = policy.reminder_denial(scope)
    assert (problem is not None) is denied
    if denied:
        # every denial names the way out — the four-state request, not a dead end
        assert "reminders:" in problem


def test_the_global_approval_ladder_is_its_own_dial(tmp_path):
    policy = load_policy(tmp_path, [], {"reminders": "global", "remind_confirm": "creations"})
    assert policy.needs_remind_confirm(creating=True) is True
    assert policy.needs_remind_confirm(creating=False) is False
    assert policy.reminders_on is True
    assert load_policy(tmp_path, [], {}).reminders_on is False


def test_the_fields_are_refused_outright_when_the_capability_is_off(tmp_path):
    """The gate rides the field and not the kind, so a kind every run may use is no way
    around it, and a run with no reminders has no fire to label."""
    off = load_policy(tmp_path, [], {})
    action = {"say": "s", "kind": "read_file", "path": "a.md",
              "remind": {"op": "add", "regex": "^util:x", "description": "d"}}
    problems = validate_action(action, grants=off)
    assert problems and "switched OFF" in problems[0]
    # the gate rides the FIELD, so an ALWAYS_KIND is not a way around it
    always = {"say": "s", "kind": "report", "title": "t",
              "remind": {"op": "add", "regex": "^util:x", "description": "d"}}
    assert validate_action(always, grants=off)
    label = {"say": "s", "kind": "report", "title": "t",
             "remind_feedback": {"id": "rem-1", "label": "would_have"}}
    assert "switched OFF" in validate_action(label, grants=off)[0]


def test_malformed_ops_are_corrected_inside_the_schema_retry_cycle(tmp_path):
    on = load_policy(tmp_path, [], {"reminders": "local"})

    def problems(**fields):
        return validate_action({"say": "s", "kind": "read_file", "path": "a.md", **fields},
                               grants=on)

    assert "must be an object" in problems(remind="add one")[0]
    assert '"add", "revise", "delete" or "dead"' in problems(remind={"op": "nope"})[0]
    assert "non-empty pattern" in problems(remind={"op": "add", "description": "d"})[0]
    assert "consequence IS" in problems(remind={"op": "add", "regex": "^util:x"})[0]
    assert "needs the `id`" in problems(remind={"op": "delete"})[0]
    assert "needs what changes" in problems(remind={"op": "revise", "id": "rem-1"})[0]
    assert "must be one of" in problems(remind_feedback={"id": "rem-1", "label": "nope"})[0]
    # …and a well-formed pair passes
    assert not problems(remind={"op": "add", "regex": "^util:x", "description": "d"},
                        remind_feedback={"id": "rem-1", "label": "would_have"})


def test_the_add_op_accepts_a_kind_and_refuses_an_unknown_one(tmp_path):
    policy = load_policy(tmp_path, [], {"reminders": "local"})
    base = {"say": "s", "kind": "read_file", "path": "a.md",
            "remind": {"op": "add", "regex": "exit 2", "description": "the gate went red",
                       "kind": "result"}}
    assert validate_action(base, grants=policy) == []
    bad = {**base, "remind": {**base["remind"], "kind": "observation"}}
    assert any("remind.kind" in p for p in validate_action(bad, grants=policy))


def test_a_global_add_says_whom_it_reaches(tmp_path):
    policy = load_policy(tmp_path, [], {"reminders": "global"})
    base = {"say": "s", "kind": "read_file", "path": "a.md",
            "remind": {"op": "add", "scope": "global", "regex": "^util:x",
                       "description": "d"}}
    problems = validate_action(base, grants=policy)
    assert problems and "remind.reach" in problems[0]
    base["remind"]["reach"] = "listed"
    assert validate_action(base, grants=policy) == []
    local = {**base, "remind": {**base["remind"], "scope": "local"}}
    assert any("belongs to a GLOBAL" in p for p in validate_action(local, grants=policy))


@pytest.mark.parametrize(("op", "fragment"), [
    ({"op": "add", "target": "no such slug!", "regex": "^util:x", "description": "d"},
     "kebab-case slug"),
    ({"op": "revise", "id": "rem-1", "target": "receiver7", "description": "d"},
     "belongs to `op=add`"),
    ({"op": "add", "target": "receiver7", "scope": "global", "reach": "universal",
      "regex": "^util:x", "description": "d"},
     "two different reaches"),
])
def test_an_op_naming_a_target_it_cannot_have_is_refused(tmp_path, op, fragment):
    policy = load_policy(tmp_path, [], {"reminders": "global"})
    problems = validate_action({"say": "s", "kind": "read_file", "path": "a.md", "remind": op},
                               grants=policy)
    assert problems and any(fragment in p for p in problems)


def test_the_dead_op_needs_a_target_an_id_and_a_reason(tmp_path):
    policy = load_policy(tmp_path, [], {"reminders": "global"})
    for op, fragment in (
            ({"op": "dead", "id": "rem-1", "description": "r"}, "needs the `target`"),
            ({"op": "dead", "target": "holder", "description": "r"}, "needs the `id`"),
            ({"op": "dead", "target": "holder", "id": "rem-1"}, "`description`"),
            ({"op": "revise", "target": "holder", "id": "rem-1", "description": "r"},
             "belongs to"),
    ):
        problems = validate_action({"say": "s", "kind": "read_file", "path": "a.md",
                                    "remind": op}, grants=policy)
        assert problems and any(fragment in p for p in problems), (op, problems)


def test_a_curated_op_is_refused_by_the_dial_before_the_store_is_read(tmp_path):
    """Naming `scope: global` is what makes the library reachable and also what the dial
    gates, so the op never becomes a turn."""
    local_only = load_policy(tmp_path, [], {"reminders": "local"})
    problems = validate_action({"say": "s", "kind": "report", "title": "t", "detail": "d",
                                "remind": {"op": "delete", "scope": "global", "id": "rem-20261002-013125-2"}},
                               grants=local_only)
    assert problems
    assert "writing the shared store is the curator's setting" in problems[0]


@pytest.mark.parametrize(("field", "cap"), [("regex", MAX_REGEX_CHARS),
                                            ("description", MAX_DESCRIPTION_CHARS)])
def test_every_capped_remind_field_states_the_cap_it_enforces(field, cap):
    """A run can otherwise learn the limit only by running into it."""
    assert f"{cap} characters" in REMIND[field]["description"]


def test_the_id_field_says_what_shape_an_id_has():
    """An id that does not match the store's own shape is refused, so the field says what
    one looks like."""
    assert "rem-" in REMIND["id"]["description"]


def test_an_over_long_caution_is_clipped_and_never_refused():
    """The field rides an action, and refusing it would cost the turn the action was for: the
    op passes, what is applied is cut to the cap, and the notice comes back beside it."""
    op = {"op": "add", "regex": "^shell: rm ", "description": "y" * (MAX_DESCRIPTION_CHARS + 50)}
    assert fields.field_problems({"say": "s", "kind": "do_nothing", "remind": op}, None) == []
    applied, notice = fields.clipped(op)
    assert applied == {**op, "description": "y" * MAX_DESCRIPTION_CHARS}
    assert "kept the first" in notice
    short = {**op, "description": "short"}
    assert fields.clipped(short) == (short, "")
