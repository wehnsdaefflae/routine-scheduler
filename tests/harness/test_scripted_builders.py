"""What the four builders of a scripted engine run GUARANTEE — `TS`, `_server`, `probe` and
`_run` of `tests/support/scripted_run.py`, which seventeen test modules import and which, before this
module, nothing asserted anything about: a builder that silently stops doing its job turns every
importer's assertion into a statement about a run that was never configured, and the suite stays
green because each importer asserts its OWN subject. Measured with the red-first harness over
six importer suites: neutering `set_capabilities` reds exactly one test, and making `probe`
inert reds three — incidental coverage, in modules whose subject is something else entirely —
while neutering the `requires:` block `_library_permission` writes, and the endpoint wiring
`_run` hands back, reds NOTHING AT ALL. So the guard belongs here, beside the fixture's own
pace guarantee, and it asserts the builders' contract directly rather than through a run that
happens to notice.
"""

from __future__ import annotations

import yaml

from scripted_run import TS, _run, _server, probe


def test_the_scripted_timestamp_is_a_run_id_the_engine_accepts():
    """Every importer passes `TS` as a run_ts and most never look at it again, so a malformed
    stamp would surface as a confusing path rather than as a failure here."""
    assert TS == "20260708-070000"
    assert len(TS) == 15 and TS[8] == "-"
    assert TS[:8].isdigit() and TS[9:].isdigit()


def test_the_server_grants_the_util_actions_its_callers_simulate(make_routine):
    """`_server`'s whole job beyond hermeticity: the routine may write and revise utils, with
    approval set so a write_util test does not block. Sixteen modules take that on trust."""
    d = make_routine(slug="testr")
    _server(d)
    caps = (yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
            or {}).get("capabilities") or {}
    assert set(caps.get("actions") or []) >= {"write_util", "revise_util",
                                              "memory_read", "memory_write"}
    assert caps.get("confirm") == "never", (
        "the default must leave write_util unblocked by approval, or every util-authoring "
        "test waits on a decision nobody answers")


def test_switching_util_authoring_off_removes_the_two_util_actions(make_routine):
    """The documented second mode. `util_authoring=None` must not merely skip the approval
    setting — it must leave a routine that cannot author a util at all."""
    d = make_routine(slug="testr")
    _server(d, util_authoring=None)
    caps = (yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
            or {}).get("capabilities") or {}
    assert set(caps.get("actions") or []) == {"memory_read", "memory_write"}
    assert "write_util" not in (caps.get("actions") or [])


def test_the_server_is_hermetic_about_the_library(make_routine):
    """Hermeticity is the other half of `_server`: the library is a sibling of the routines
    home that holds only what a test puts there, so a sub-workflow falls back to the builtin
    body and a util action on a missing name observes "missing" instead of reaching the real
    library."""
    d = make_routine(slug="testr")
    s = _server(d)
    assert s.routines_home == d.parent
    assert s.libraries_home == d.parent.parent / "test-library"
    assert not (s.libraries_home / "utils").exists()


def test_the_library_permission_carries_the_requires_block_it_was_given(make_routine):
    """The neuter that reds nothing anywhere: the `requires:` block IS the permission's
    content, and a permission granting no action is indistinguishable from one granting two
    until something reads the file."""
    d = make_routine(slug="testr")
    s = _server(d)
    doc = (s.permissions_home / "util-authoring.md").read_text(encoding="utf-8")
    front = yaml.safe_load(doc.split("---")[1])
    assert front["requires"]["actions"] == ["write_util", "revise_util"]
    assert len(front["tags"]) >= 3, "the library linter demands three or more tags"
    assert doc.startswith("---") and "# permission: util-authoring" in doc


def test_the_probe_is_an_action_that_really_writes():
    """Nine modules use `probe` as "a generic successful effectful action". An inert probe —
    `do_nothing` carries no effect — reds three of them for reasons that read like defects in
    their own subjects, so the contract is asserted here: it writes, and it carries the say."""
    action = probe(say="Doing work.")
    assert action["kind"] == "write_file"
    assert action["path"] == "state/probe.txt"
    assert action["content"] == "probe"
    assert action["say"] == "Doing work."


def test_the_probe_carries_whatever_narration_its_caller_passes():
    """Several callers assert on the say they passed, which only works if the builder does not
    substitute its own default."""
    assert probe(say="A different line.")["say"] == "A different line."
    assert probe()["say"] == "Doing work."


def test_the_run_builder_hands_back_the_five_things_its_callers_unpack(make_routine, scripted):
    """`_run`'s contract is its RETURN SHAPE — the routine dir, the scripted endpoint, the
    status, the run dir and the parsed events — and the endpoint must still hold the calls the
    run made. Neutering that last part reds nothing anywhere, because every importer unpacks
    the five and then reads only the element it cares about; the two-reply script is the
    harness's real shape, since a finish with no grounded action is deferred."""
    from scripted_endpoint import finish

    d, ep, status, run_dir, events = _run(make_routine, scripted, [probe(), finish()])
    assert d.is_dir() and d.name == "testr"
    assert status == "ok"
    assert run_dir == d / "runs" / TS
    assert (run_dir / "transcript.jsonl").is_file()
    assert [e["type"] for e in events][:1] == ["header"], (
        "the parsed events are the WHOLE transcript from its first line, which every caller "
        f"filters by type: {[e['type'] for e in events][:3]}")
    assert any(e["type"] == "finish" for e in events)
    assert len(ep.calls) == 2, (
        "one endpoint call per scripted turn, recorded — every caller that asserts on a prompt "
        f"reads ep.calls[i]: {len(ep.calls)}")


def test_the_run_builder_takes_the_slug_and_stamp_its_callers_override(make_routine, scripted):
    """Two keyword arguments carry provenance into assertions elsewhere: callers pass a slug to
    read health rows by routine, and the stamp to find the run dir. A builder that ignored
    either would send those assertions looking in the default run's dir."""
    from scripted_endpoint import finish

    d, _ep, status, run_dir, _events = _run(make_routine, scripted, [probe(), finish()],
                                            slug="namedr", ts="20260709-080000")
    assert status == "ok"
    assert d.name == "namedr"
    assert run_dir == d / "runs" / "20260709-080000"
