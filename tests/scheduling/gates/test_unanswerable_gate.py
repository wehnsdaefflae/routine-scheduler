"""A gate answers "no work" only when it KNOWS. Whatever keeps it from an answer - a crash, a
timeout, a word outside the protocol, a missing script, a jail that cannot be built - admits the
fire, records why, and files `fire_gate_failed`, because nothing judged that run.
"""

from __future__ import annotations

import pytest

from gate_admission import earlier, fake_engine, finish, ok_run, script, skip_body, use
from helpers import health_events
from rsched.core.paths import read_json
from rsched.daemon import engine_process
from rsched.scheduling.gates import child


async def _admitted_by_ignorance(runner, cfg, marker) -> str:
    """Fire: the engine starts, and every record says that no gate decided it. The reason."""
    _, run, st = await finish(runner, cfg)
    assert marker.exists(), "an unanswerable gate must admit the fire, not kill it"
    assert st.get("outcome") != "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "error"
    [event] = health_events(runner.server.routines_home, event="fire_gate_failed")
    assert (event["routine"], event["run_id"]) == (cfg.slug, run.run_id)
    assert "ADMITTED" in event["detail"] and gate["reason"][:200] in event["detail"]
    assert health_events(runner.server.routines_home, event="run_failed") == []
    return gate["reason"]


@pytest.mark.parametrize(("body", "says"), [
    ('raise RuntimeError("the queue file is unreadable")', "the queue file is unreadable"),
    ('import sys; print("sentinel", file=sys.stderr); sys.exit(7)', "rc=7 — sentinel"),
    ('print("junk")', "Expecting value"),
    ("", "Expecting value"),
    ('print(\'{"version":true,"decision":"skip","reason":"x"}\')', "version was True"),
    # every value right and the key set not: named, or its author cannot find the fault
    ('print(\'{"version":1,"decision":"skip","reason":"x","verdict":"due"}\')',
     "extra keys not allowed here: verdict"),
    ('print("x" * 20000)', "exceeded 16 KiB"),
    ('import sys; sys.stderr.write("x" * 20000)', "exceeded 16 KiB"),
    ('"""gate — predicate\ncalls: other\n"""\n' + skip_body(), "calls: is not"),
    ('"""gate — predicate\nsecrets: TOKEN\n"""\n' + skip_body(), "secrets missing"),
    ('# /// script\n# dependencies = ["requests"]\n# ///\n' + skip_body(), "preprovisioned"),
    (None, "FileNotFoundError"),
])
async def test_a_predicate_that_gives_no_answer_admits_the_fire(setup_gate, monkeypatch, body,
                                                                says):
    cfg, _, runner = setup_gate
    if body is not None:
        script(cfg, body)
    assert says in await _admitted_by_ignorance(runner, cfg, fake_engine(monkeypatch, cfg))


async def test_a_predicate_that_never_answers_admits_the_fire_at_its_deadline(setup_gate,
                                                                             monkeypatch):
    cfg, _, runner = setup_gate
    cfg.run_gate.timeout_s = 1
    script(cfg, "import time; time.sleep(30)")
    reason = await _admitted_by_ignorance(runner, cfg, fake_engine(monkeypatch, cfg))
    assert "deadline exceeded (1s, including preparation)" in reason


async def test_a_predicate_linked_from_outside_the_routine_is_not_run(setup_gate, monkeypatch,
                                                                     tmp_path):
    cfg, _, runner = setup_gate
    external = tmp_path / "external.py"
    external.write_text(skip_body())
    (cfg.dir / "scripts/admit.py").symlink_to(external)
    reason = await _admitted_by_ignorance(runner, cfg, fake_engine(monkeypatch, cfg))
    assert "must be a contained regular file" in reason


async def test_a_check_on_a_folder_the_routine_was_not_granted_is_not_asked(setup_gate, monkeypatch,
                                                                           tmp_path):
    cfg, _, runner = setup_gate
    (tmp_path / "elsewhere").mkdir()
    use(cfg, {"kind": "files_changed", "paths": [str(tmp_path / "elsewhere")]})
    ok_run(cfg, earlier())
    reason = await _admitted_by_ignorance(runner, cfg, fake_engine(monkeypatch, cfg))
    assert "outside this routine's filesystem roots" in reason


@pytest.mark.parametrize("mode", ["strict", "permissive", "off"])
async def test_without_a_jail_nothing_is_asked_whatever_the_server_allows(setup_gate, monkeypatch,
                                                                          mode):
    """The refusal must not offer a server mode as the way out: none of them relaxes a gate."""
    cfg, server, runner = setup_gate
    server.sandbox = mode
    script(cfg, skip_body())
    original = child._bootstrap_cmd

    def without_landlock():
        cmd = original()
        cmd[-1] = cmd[-1].replace(
            "child_main()",
            "import rsched.sandbox.sandbox as s; s.available = lambda: False; child_main()")
        return cmd
    monkeypatch.setattr(child, "_bootstrap_cmd", without_landlock)
    await _admitted_by_ignorance(runner, cfg, fake_engine(monkeypatch, cfg))
    [run_dir] = (cfg.dir / "runs").iterdir()
    error = (run_dir / "gate-stderr.txt").read_text()
    assert "Landlock is unavailable" in error
    assert "enable the required kernel/LSM support" in error
    assert "set `sandbox: permissive`" not in error
    assert "Changing server sandbox mode cannot relax" in error


# ---- one check of several that cannot be read --------------------------------------------------


async def test_a_check_that_cannot_be_read_admits_the_fire_by_default(setup_gate, monkeypatch):
    """The row says the answer was unknown, so a reader can tell this admission from one by work."""
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "files_changed", "id": "intake",
              "paths": [str(cfg.dir / "no-such-folder")]})
    ok_run(cfg, earlier())
    marker = fake_engine(monkeypatch, cfg)
    _, run, _ = await finish(runner, cfg)
    assert marker.exists()
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "run"
    row, = gate["checks"]
    assert row["unknown"] is True and row["work"] is True
    assert "could not check" in row["reason"]
    assert "on_unknown" not in row          # the default is not recorded as a choice


async def test_a_check_declared_fail_closed_skips_when_it_cannot_be_read(setup_gate,
                                                                        monkeypatch):
    """`on_unknown: skip` is the routine declaring that an unreadable signal means no work; without
    it a source that stays unreadable admits every fire. The reason still names what could not
    be checked."""
    cfg, _, runner = setup_gate
    use(cfg, {"kind": "files_changed", "id": "intake", "on_unknown": "skip",
              "paths": [str(cfg.dir / "no-such-folder")]})
    ok_run(cfg, earlier())
    monkeypatch.setattr(engine_process, "engine_cmd",
                        lambda *a, **k: pytest.fail("the fire was admitted"))
    _, run, st = await finish(runner, cfg)
    assert st["outcome"] == "skipped"
    gate = read_json(run.run_dir / "gate.json")
    assert gate["decision"] == "skip"
    row, = gate["checks"]
    assert row["unknown"] is True and row["work"] is False
    assert row["on_unknown"] == "skip"
    assert "could not check" in row["reason"] and "no work" in row["reason"]


# ---- what the record says -----------------------------------------------------------------------


def test_the_last_stderr_line_rides_the_exit_code():
    """A traceback ends with the exception that caused it, so the last non-empty line is the
    diagnosis; an empty stream adds nothing."""
    assert child._diagnosis(bytearray(b"")) == ""
    assert child._diagnosis(bytearray(b"  \n\n")) == ""
    said = child._diagnosis(bytearray(b"--- script\nTraceback\nGateError: calls: is not\n"))
    assert said == " — GateError: calls: is not"
    assert len(child._diagnosis(bytearray(b"x" * 9000))) <= 403


def test_every_protocol_clause_names_its_own_breach():
    """What was wrong with THIS object, not what a correct one looks like: no wording of the
    contract tells an author that an extra key rejects as hard as a missing one."""
    three = {"version", "decision", "reason"}
    ok = {"version": 1, "decision": "run", "reason": "due"}
    assert child._protocol_breach(ok, three) == ""
    assert "not a JSON object" in child._protocol_breach([1], three)
    assert "missing decision, reason" in child._protocol_breach({"version": 1}, three)
    assert child._protocol_breach(ok | {"checks": []}, three | {"checks"}) == ""
    extra = child._protocol_breach(ok | {"verdict": "x", "counts": 1}, three)
    assert "extra keys not allowed here: counts, verdict" in extra, extra
    assert "and nothing else" in extra
    assert "not 1" in child._protocol_breach(ok | {"version": True}, three)
    assert "not run or skip" in child._protocol_breach(ok | {"decision": "maybe"}, three)
    assert "not a string" in child._protocol_breach(ok | {"reason": 3}, three)
    assert "0 characters" in child._protocol_breach(ok | {"reason": "  "}, three)
    assert "1001 characters" in child._protocol_breach(ok | {"reason": "x" * 1001}, three)
