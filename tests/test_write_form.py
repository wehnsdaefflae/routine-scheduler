"""D342 — a memory_write that CREATES its note renders `mode=create`, so a caution about
whole-note REPLACEMENT stops holding the creations it could never apply to (23 of 26 holds in
three censuses were labelled `could_not` by the routines themselves, ~7 interrupts a day), while
the operator's row keeps its exact regex; and because `canon` must stay a pure function of the
action — `hold.rearm` re-renders it AFTER the write, when the note now exists, and every replay
renders archived turns long after the file changed — the fact is stamped once at the judge seam
and recorded as an EVENT mark, which these tests pin from both ends.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

from rsched.engine.actions import eventmarks, writeform
from rsched.engine.actions.actionschema import canon
from rsched.engine.loop import hold

#: The operator's own shared row (rem-20261204-010313-1), verbatim.
OPERATOR_REGEX = re.compile(r"^memory_write name=\S+ mode=replace")

CREATE = {"kind": "memory_write", "name": "a-new-note", "content": "x", "about": "y"}
REPLACE = {"kind": "memory_write", "name": "a-mature-note", "content": "x", "about": "y"}


def _ctx(tmp_path: Path) -> SimpleNamespace:
    """A run whose routine dir holds one mature note and not the other."""
    (tmp_path / ".memory").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".memory" / "a-mature-note.md").write_text("mature\n", encoding="utf-8")
    return SimpleNamespace(routine=SimpleNamespace(dir=tmp_path))


def test_a_creation_renders_create_and_a_replacement_still_renders_replace(tmp_path):
    ctx = _ctx(tmp_path)
    assert canon(writeform.stamp(dict(CREATE), ctx)) == "memory_write name=a-new-note mode=create"
    assert canon(writeform.stamp(dict(REPLACE), ctx)) == \
        "memory_write name=a-mature-note mode=replace"


def test_the_operators_row_stops_matching_creations_and_still_matches_replacements(tmp_path):
    """His whole requirement: the row keeps its exact regex and simply stops matching."""
    ctx = _ctx(tmp_path)
    assert not OPERATOR_REGEX.match(canon(writeform.stamp(dict(CREATE), ctx)))
    assert OPERATOR_REGEX.match(canon(writeform.stamp(dict(REPLACE), ctx)))


def test_the_other_forms_are_untouched(tmp_path):
    ctx = _ctx(tmp_path)
    edit = {"kind": "memory_write", "name": "a-mature-note", "anchor": "a", "replacement": "b"}
    delete = {"kind": "memory_write", "name": "a-mature-note", "delete": True}
    assert canon(writeform.stamp(edit, ctx)) == "memory_write name=a-mature-note mode=edit"
    assert canon(writeform.stamp(delete, ctx)) == "memory_write name=a-mature-note mode=delete"
    # a util install is a different modal kind and reads its own form
    util = {"kind": "write_util", "name": "u", "path": "p", "content": "c"}
    assert canon(writeform.stamp(util, ctx)) == "write_util name=u mode=install"


def test_a_name_the_disk_cannot_answer_for_is_left_unstamped(tmp_path):
    """The stamp runs before the action is validated, so a name too long to be a file reaches the
    disk check: it must leave the action unmarked, never raise out of the judge and end the run."""
    action = {**CREATE, "name": "n" * 300}
    assert writeform.stamp(action, _ctx(tmp_path)) is action


def test_an_edit_that_also_carries_content_is_not_marked_as_creating(tmp_path):
    """The one case the `content is None` check cannot catch: an action carrying BOTH an anchor
    and content is an EDIT (`write_mode` reads the anchor first), so marking it as a creation
    would record a fact about the turn that is simply untrue — and the mark is read back by
    every replay.
    """
    ctx = _ctx(tmp_path)
    both = {"kind": "memory_write", "name": "a-new-note", "anchor": "a", "replacement": "b",
            "content": "x"}
    assert writeform.creates(both, tmp_path) is False
    assert eventmarks.of(writeform.stamp(both, ctx)) == {}
    assert canon(writeform.stamp(both, ctx)) == "memory_write name=a-new-note mode=edit"


def test_canon_itself_never_reads_the_disk(tmp_path):
    """The invariant the whole design rests on: an UNSTAMPED creation renders `replace`, so no
    reader of `canon` can depend on the filesystem — `hold.rearm` and every replay call it at a
    moment when the note's existence has already changed.
    """
    assert canon(dict(CREATE)) == "memory_write name=a-new-note mode=replace"
    assert writeform.creates(dict(CREATE), None) is False      # no reading, no claim


def test_the_hold_key_a_creation_arms_is_the_one_rearm_clears(tmp_path):
    """The failure that rules out reading the disk inside `canon`: the note EXISTS by the time
    `rearm` runs, so a disk-reading rendering would arm one key and clear another — and a SECOND
    whole-note write in the same run would then go unheld, inverting the protection.
    """
    ctx = _ctx(tmp_path)
    action = writeform.stamp(dict(CREATE), ctx)
    loop = SimpleNamespace(holds=set())
    hold.configure(loop)
    key = hold.reminder_key("rem-1", canon(action))
    hold.mark_held(loop, "reminder", key)
    assert hold.held_before(loop, "reminder", key)
    # the write happened: the note now exists, and the action object is unchanged
    (tmp_path / ".memory" / "a-new-note.md").write_text("written\n", encoding="utf-8")
    hold.rearm(loop, action)
    assert not hold.held_before(loop, "reminder", key), "rearm must clear the key it armed"


def test_a_replayed_turn_renders_what_the_live_turn_rendered(tmp_path):
    """`canon` is replayed over archived turns; one turn must not render two strings over time.
    The payload alone cannot say it — the mark rides the EVENT.
    """
    ctx = _ctx(tmp_path)
    action = writeform.stamp(dict(CREATE), ctx)
    live = canon(action)
    event = {"type": "assistant_action", "payload": dict(action), **eventmarks.of(action)}
    # the note exists by replay time, and the payload is a plain dict — neither may matter
    (tmp_path / ".memory" / "a-new-note.md").write_text("written\n", encoding="utf-8")
    assert canon(json.loads(json.dumps(event["payload"]))) != live      # the payload cannot
    assert canon(writeform.restored(event)) == live                    # the event can


def test_the_mark_is_an_event_key_and_never_a_payload_key(tmp_path):
    """What is recorded, replayed to the model and sent back stays the action the model wrote."""
    ctx = _ctx(tmp_path)
    action = writeform.stamp(dict(CREATE), ctx)
    assert eventmarks.of(action) == {"creates": True}
    assert dict(action) == CREATE                      # nothing added to the action itself
    assert "creates" not in json.loads(json.dumps(dict(action)))
    assert eventmarks.of(writeform.stamp(dict(REPLACE), ctx)) == {}


def test_the_marks_seam_carries_every_source(tmp_path):
    """`eventmarks.of` is the one seam `loop._land` calls, so a mark nobody records is a fact
    the next reader cannot have — an alias spelling and a write form must both come through it.
    """
    from rsched.engine.actions import kindaliases

    spelled = kindaliases.stamp({"kind": "util", "name": "websearch"},
                                written={"kind": "websearch", "args": ["q"]})
    assert eventmarks.of(spelled) == {"spelled": "websearch"}
    assert eventmarks.of({"kind": "read_file", "path": "x"}) == {}


def test_an_unreadable_context_leaves_the_rendering_exactly_as_it_was(tmp_path):
    """Best-effort by design: the stamp claims a fact, so no reading means no claim — and the
    string is then what it was before this existed.
    """
    assert canon(writeform.stamp(dict(CREATE), None)) == "memory_write name=a-new-note mode=replace"
    assert canon(writeform.stamp(dict(CREATE), SimpleNamespace())) == \
        "memory_write name=a-new-note mode=replace"
