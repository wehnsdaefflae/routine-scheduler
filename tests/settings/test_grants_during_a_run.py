"""Access granted while a run is going reaches its very next call, though an edit of the same setting
waits for the next run: the note the run reads must not tell it to stop trying what now works."""

from __future__ import annotations

import pytest

from helpers import run_context, server_config
from rsched.engine.actions.exec_env import _machine_env
from rsched.sandbox import sandbox
from rsched.settings import configflow


@pytest.fixture
def ctx(make_routine, tmp_path):
    """A run of a routine whose config grants nothing."""
    return run_context(make_routine("grantee"), "20261105-000000",
                       server=server_config(routines_home=tmp_path))


def test_a_granted_folder_is_in_the_next_jail(ctx, tmp_path):
    """A write grant implies read."""
    read, write = tmp_path / "readable", tmp_path / "granted"
    before = sandbox.policy_for_ctx(ctx)
    assert not {read, write} & {*before.read_roots, *before.write_roots}
    ctx.granted_now |= {f"fs-read:{read}", f"fs-write:{write}"}
    after = sandbox.policy_for_ctx(ctx)
    assert {read, write} <= set(after.read_roots)
    assert write in after.write_roots and read not in after.write_roots


def test_a_granted_machine_is_in_the_next_calls_environment(ctx):
    assert _machine_env(ctx, "remote") == {}
    ctx.granted_now.add("machine:lanbox")
    assert {"RSCHED_MACHINES", "RSCHED_MACHINE_KEYS"} <= set(_machine_env(ctx, "remote"))


@pytest.mark.parametrize("field", ["fs_read_roots", "fs_write_roots", "machines"])
def test_the_note_on_an_edit_says_a_request_decided_now_still_arrives(field):
    assert configflow.classify([field]) == ([], [field], [])
    note = configflow.change_note([field], {})
    assert field in note and "takes effect at your NEXT RUN" in note
    said = " ".join(note.split())
    assert "an access-REQUEST" in said and "decided mid-run" in said
    assert "config edit does not" in said
