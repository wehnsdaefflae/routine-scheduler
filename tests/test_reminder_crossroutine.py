"""D152-C step 2 — a hook may be set for ANOTHER routine, and the target decides its fate."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from helpers import seed_local_reminders
from rsched.engine.reminders import ops
from rsched.engine.reminders.layer import ReminderState
from rsched.hooks import mirror as hookmirror
from rsched.hooks import store as hookstore
from rsched.reminders import liveset, store
from rsched.reminders.store import Reminder


def _rem(rid="rem-1", regex="^util:danger", desc="it deletes the target", kind="action",
         scope="local", owner="", reach="", **stats):
    return Reminder(id=rid, regex=regex, description=desc, scope=scope, kind=kind, owner=owner,
                    created_run="r:1", stats={**store.blank_stats(), **stats},
                    reach=reach or ("universal" if scope == "global" else ""))


def _dispose(routine_dir, rid, disposition, run_id=""):
    """`store.dispose` plus the hook row the engine appends beside it
    (`hookmirror.reminder_disposed`): the disposition a run holds is read from the stream."""
    held = next(r for r in store.load_local(routine_dir)[0] if r.id == rid)
    out = store.dispose(routine_dir, rid, disposition, run_id=run_id)
    hookmirror.record_reminder(routine_dir.parent, record=held.as_record(),
                               routine=routine_dir.name, run_id=run_id,
                               target=routine_dir.name, disposition=disposition)
    return out


# --- the owner is part of a hook's identity ------------------------------------------------

def test_a_record_without_an_owner_is_its_holders_own(tmp_path):
    """Every reminder written before step 2 is one the routine left for itself."""
    path = store.local_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"reminders": [
        {"id": "rem-old", "regex": "^util:danger", "description": "d",
         "created_run": "r:0", "stats": store.blank_stats()}]}), encoding="utf-8")
    loaded, _ = store.load_local(tmp_path)
    assert loaded[0].owner == ""          # "" means: mine, nobody else set it
    assert loaded[0].foreign is False


def test_an_owner_round_trips_and_marks_the_hook_foreign(tmp_path):
    seed_local_reminders(tmp_path, [_rem(rid="rem-f", owner="watcher")], {})
    loaded, _ = store.load_local(tmp_path)
    assert (loaded[0].owner, loaded[0].foreign) == ("watcher", True)


# --- setting one for another routine -------------------------------------------------------

def test_set_for_writes_into_the_targets_own_store_and_stamps_the_owner(tmp_path):
    """The delivery shape a report already uses: the sender writes into the target's file."""
    target = tmp_path / "routines" / "builder"
    (target / "state").mkdir(parents=True)
    added = store.set_for(target, regex="^shell: git push", description="it publishes at once",
                          kind="action", owner="watcher", run_ts="20261001-120000")
    loaded, _ = store.load_local(target)
    assert [r.id for r in loaded] == [added.id]
    assert (loaded[0].owner, loaded[0].foreign) == ("watcher", True)
    assert loaded[0].regex == "^shell: git push"


def test_set_for_refuses_to_exceed_the_targets_cap(tmp_path):
    """The cap is a runaway backstop on the TARGET's turns, so a foreign writer obeys it too."""
    target = tmp_path / "routines" / "builder"
    (target / "state").mkdir(parents=True)
    seed_local_reminders(target, [_rem(rid=f"rem-{n}", regex=f"^util:x{n}")
                                  for n in range(store.MAX_LOCAL)], {})
    with pytest.raises(store.ReminderCapError):
        store.set_for(target, regex="^util:one-too-many", description="d", kind="action",
                      owner="watcher", run_ts="20261001-120000")


def test_set_for_will_not_duplicate_a_live_pattern_of_the_same_kind(tmp_path):
    target = tmp_path / "routines" / "builder"
    (target / "state").mkdir(parents=True)
    store.set_for(target, regex="^shell: git push", description="d", kind="action",
                  owner="watcher", run_ts="20261001-120000")
    with pytest.raises(store.ReminderDuplicateError):
        store.set_for(target, regex="^shell: git push", description="again", kind="action",
                      owner="watcher", run_ts="20261001-120001")
    # the same pattern on a DIFFERENT kind is a different consequence class and is allowed
    second = store.set_for(target, regex="^shell: git push", description="the result of it",
                           kind="result", owner="watcher", run_ts="20261001-120001")
    assert second.kind == "result"


# --- the target's disposition wins ---------------------------------------------------------

@pytest.mark.parametrize("disposition", list(store.DISPOSITIONS))
def test_every_disposition_round_trips_in_the_targets_own_store(tmp_path, disposition):
    seed_local_reminders(tmp_path, [_rem(rid="rem-f", owner="watcher")], {})
    store.dispose(tmp_path, "rem-f", disposition)
    loaded, _ = store.load_local(tmp_path)
    if disposition == "remove":
        assert loaded == []
        return
    assert loaded[0].disposition == disposition


def test_a_muted_hook_stays_in_the_store_but_leaves_the_live_set(tmp_path):
    """`mute` is the target's "not this run" — the definition survives for its owner to see."""
    seed_local_reminders(tmp_path, [_rem(rid="rem-f", owner="watcher")], {})
    _dispose(tmp_path, "rem-f", "mute", run_id="builder:20261018-130004")
    home = tmp_path / "lib" / "reminders"
    assert [r.id for r in liveset.active(tmp_path, home, "local",
                                         run_id="builder:20261018-130004")] == []
    loaded, _ = store.load_local(tmp_path)
    assert loaded[0].disposition == "mute"
    assert loaded[0].muted_run == "builder:20261018-130004"


# --- F697: a mute lasts exactly one run ----------------------------------------------------

def test_a_mute_expires_with_the_run_that_made_it(tmp_path):
    """The defect F697 names: a mute was documented as run-scoped and stored as permanent."""
    home = tmp_path / "lib" / "reminders"
    seed_local_reminders(tmp_path, [_rem(rid="rem-f", owner="watcher")], {})
    muting = "builder:20261018-130004"
    _dispose(tmp_path, "rem-f", "mute", run_id=muting)
    assert [r.id for r in liveset.active(tmp_path, home, "local", run_id=muting)] == []
    later = "builder:20261019-030004"
    assert [r.id for r in liveset.active(tmp_path, home, "local", run_id=later)] == ["rem-f"]


def test_a_mute_with_no_stamp_has_expired(tmp_path):
    """Records written before the stamp existed are exactly the permanent silences F697 is
    about, so they read as expired: the hook is live again, which is the documented behaviour.
    """
    stale = Reminder(**{**_rem(rid="rem-old", owner="watcher").as_record(),
                        "disposition": "mute", "muted_run": ""})
    seed_local_reminders(tmp_path, [stale], {})
    home = tmp_path / "lib" / "reminders"
    assert [r.id for r in liveset.active(tmp_path, home, "local",
                                         run_id="builder:20261019-030004")] == ["rem-old"]


def test_keeping_a_hook_muted_earlier_in_the_same_run_clears_the_stamp(tmp_path):
    """The holder's last word in the run counts: `keep` after `mute` makes it live again."""
    seed_local_reminders(tmp_path, [_rem(rid="rem-f", owner="watcher")], {})
    run = "builder:20261018-130004"
    _dispose(tmp_path, "rem-f", "mute", run_id=run)
    _dispose(tmp_path, "rem-f", "keep", run_id=run)
    loaded, _ = store.load_local(tmp_path)
    assert (loaded[0].disposition, loaded[0].muted_run) == ("keep", "")
    home = tmp_path / "lib" / "reminders"
    assert [r.id for r in liveset.active(tmp_path, home, "local", run_id=run)] == ["rem-f"]


def test_the_owner_cannot_overwrite_a_disposition_the_target_made(tmp_path):
    """A foreign hook the target REMOVED must not come back because its owner set it again."""
    target = tmp_path / "routines" / "builder"
    (target / "state").mkdir(parents=True)
    added = store.set_for(target, regex="^shell: git push", description="d", kind="action",
                          owner="watcher", run_ts="20261001-120000")
    store.dispose(target, added.id, "remove")
    with pytest.raises(store.ReminderRefusedError):
        store.set_for(target, regex="^shell: git push", description="d", kind="action",
                      owner="watcher", run_ts="20261001-160000")
    # …and the refusal is about THIS pattern only: the owner may still set a different one
    other = store.set_for(target, regex="^shell: git tag", description="d", kind="action",
                          owner="watcher", run_ts="20261001-160000")
    assert other.regex == "^shell: git tag"


def test_a_removal_by_the_target_is_remembered_so_the_refusal_survives_the_run(tmp_path):
    target = tmp_path / "routines" / "builder"
    (target / "state").mkdir(parents=True)
    added = store.set_for(target, regex="^shell: git push", description="d", kind="action",
                          owner="watcher", run_ts="20261001-120000")
    store.dispose(target, added.id, "remove")
    raw = json.loads(store.local_path(target).read_text(encoding="utf-8"))
    assert raw["refused"] == [{"owner": "watcher", "regex": "^shell: git push",
                              "kind": "action"}]


def test_revising_a_hook_whose_mute_expired_records_no_new_mute(tmp_path):
    """The stream's last row about an id is the latest fact, so a definition write must not
    repeat an earlier run's mute as if the revising run had decided it."""
    holder = tmp_path / "builder"
    (holder / "state").mkdir(parents=True)
    held = replace(_rem(rid="rem-f", owner="watcher"), disposition=store.MUTE, muted_run="b:0")
    seed_local_reminders(holder, [held], {})
    loop = SimpleNamespace(
        reminders=ReminderState(live=[held]),
        ctx=SimpleNamespace(routine=SimpleNamespace(dir=holder, slug="builder"), run_id="b:1",
                            grants=None, server=SimpleNamespace(routines_home=tmp_path)))
    note = ops.apply_ops(loop, {"remind": {"op": "revise", "id": "rem-f",
                                           "description": "narrower"}}, 0.0)
    assert "rem-f revised" in note
    row = hookstore.read_hooks(tmp_path)[-1]
    assert (row.payload["description"], row.disposition) == ("narrower", "keep")
