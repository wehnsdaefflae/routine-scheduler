"""What the builders of a scripted engine run GUARANTEE (tests/support/scripted_run.py). A builder
that silently stops doing its job turns every importer's assertion into a statement about a run
that was never configured, and stays green because each importer asserts its own subject."""

from __future__ import annotations

import pytest
import yaml

from helpers import routine_yaml
from scripted_endpoint import finish
from scripted_run import TS, probe, run_scripted, scripted_server


@pytest.mark.parametrize(("util_authoring", "actions"), [
    ({}, {"write_util", "revise_util", "memory_read", "memory_write"}),
    ({"util_authoring": None}, {"memory_read", "memory_write"}),
])
def test_the_server_grants_the_actions_its_callers_simulate(make_routine, util_authoring, actions):
    """Unasked, util authoring needs no approval, or every test of it waits on a decision nobody
    answers; switched off, the routine cannot author a util at all."""
    d = make_routine()
    scripted_server(d, **util_authoring)
    caps = routine_yaml(d)["capabilities"]
    assert set(caps["actions"]) == actions
    assert caps.get("confirm") == (None if util_authoring else "never")


def test_the_server_is_hermetic_about_the_library(make_routine):
    """The library holds only what a test puts there, so a missing util is observed as missing
    instead of being found in the real one."""
    d = make_routine()
    server = scripted_server(d)
    assert server.routines_home == d.parent
    assert server.libraries_home == d.parent.parent / "test-library"
    assert not (server.libraries_home / "utils").exists()


def test_the_library_permission_carries_the_requires_block_it_was_given(make_routine):
    """A permission granting no action reads like one granting two until something opens it."""
    server = scripted_server(make_routine())
    doc = (server.permissions_home / "util-authoring.md").read_text(encoding="utf-8")
    front = yaml.safe_load(doc.split("---")[1])
    assert front["requires"]["actions"] == ["write_util", "revise_util"]
    assert len(front["tags"]) >= 3, "the library linter demands three or more tags"
    assert doc.startswith("---")
    assert "# permission: util-authoring" in doc


def test_the_probe_is_an_action_that_really_writes():
    """An inert probe would red its callers for reasons that read like defects of their own."""
    assert probe(say="Another line.") == {"say": "Another line.", "kind": "write_file",
                                          "path": "state/probe.txt", "content": "probe"}
    assert probe()["say"] == "Doing work."


@pytest.mark.parametrize(("override", "slug", "ts"), [
    ({}, "testr", "20260708-070000"),
    ({"slug": "namedr", "ts": "20260709-080000"}, "namedr", "20260709-080000"),
])
def test_the_run_builder_hands_back_the_five_things_its_callers_unpack(
        make_routine, scripted, override, slug, ts):
    """The routine dir, the endpoint still holding the calls the run made, the status, the run
    dir under the stamp it was given, and the WHOLE transcript from its header on."""
    d, ep, status, run_dir, events = run_scripted(make_routine, scripted, [probe(), finish()],
                                                  **override)
    assert (d.name, status, run_dir) == (slug, "ok", d / "runs" / ts)
    assert (d / "state/probe.txt").read_text(encoding="utf-8") == "probe"
    assert (run_dir / "transcript.jsonl").is_file()
    assert (events[0]["type"], events[-1]["type"]) == ("header", "finish")
    assert len(ep.calls) == 2, "one call per scripted turn"


def test_the_default_stamp_is_a_run_id_the_engine_accepts():
    day, _, clock = TS.partition("-")
    assert (len(day), len(clock)) == (8, 6)
    assert (day + clock).isdigit()
