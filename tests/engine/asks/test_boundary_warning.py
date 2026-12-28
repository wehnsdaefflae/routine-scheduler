"""A request to write in a folder says on its card who writes there from the other side of the
virtual machine's boundary."""

from __future__ import annotations

import yaml

from ask_loops import ask_loop, pending_records
from helpers import run_context, server_config
from rsched.engine.asks import protocol


def _ask(ctx, entity: str) -> dict:
    protocol.handle_ask(ask_loop(ctx), {"kind": "ask_user", "question": "May I write there?",
                                        "request": [entity], "mode": "deferred"}, 0.01)
    return next(r for r in pending_records(ctx.root_routine_dir) if r["request"] == [entity])


def test_only_a_request_to_write_where_the_other_side_writes_carries_the_warning(tmp_path, make_routine):
    ctx = run_context(make_routine(slug="asks"), "20260728-070000",
                      server=server_config(routines_home=tmp_path / "routines"))
    shared = tmp_path / "shared"
    shared.mkdir()
    other = ctx.server.routines_home / "other"
    other.mkdir(parents=True, exist_ok=True)
    (other / "routine.yaml").write_text(yaml.safe_dump(
        {"slug": "other", "description": "d", "isolation": "vm", "fs_write_roots": [str(shared)]}))
    warned = _ask(ctx, f"fs-write:{shared}")["question"]
    assert warned.startswith("May I write there?\n\n[")
    assert "is also written by other, whose commands run in the virtual machine" in warned
    assert _ask(ctx, f"fs-read:{shared}")["question"] == "May I write there?"
