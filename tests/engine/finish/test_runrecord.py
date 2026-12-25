"""The durable run record's two halves (engine/finish/runrecord.py): the FINGERPRINT — what made the
run — and QUALITY — how it went. A routine's input changes from run to run, so conclusions about
a change are drawn from these, compared across the runs on either side of it."""

from __future__ import annotations

import json
from types import SimpleNamespace

from ctx_builders import make_ctx
from helpers import server_for
from rsched import __version__
from rsched.config import load_routine
from rsched.engine.finish import runrecord
from rsched.engine.loop.history import prior_counters
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish, write_file

TS = "20261008-140000"
DONE_WHEN_MD = """# Run flow

Do the job.

## Done when

- d1 — the digest is written
- d2 — the link resolves
"""


def _records(d) -> list[dict]:
    stream = d.parent / ".control" / "workflow-usage.jsonl"
    return [json.loads(x) for x in stream.read_text(encoding="utf-8").splitlines()]


def test_a_run_records_what_made_it_and_how_it_went(make_routine, scripted, monkeypatch):
    from rsched.engine.finish import verifier
    from rsched.messages.inbox import file_message

    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: [])
    d = make_routine(slug="recorded", workflow_md=DONE_WHEN_MD)

    def interrupted():
        file_message(d, "use the short form", via="web")      # reaches the run mid-work
        return write_file("state/a.txt")

    scripted([interrupted, write_file("state/b.txt"),
              {**finish(), "accounting": ["d1 met: state/a.txt written",
                                          "d2 unmet: the host was down"]}])
    status, _run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    (rec,) = [r for r in _records(d) if r["depth"] == 0]
    fp, q = rec["fingerprint"], rec["quality"]
    assert fp["engine"] == __version__ and fp["model"] and isinstance(fp["rules"], dict)
    assert len(fp["config"]) == 10
    assert (q["owed"], q["met"], q["unmet"], q["not_due"]) == (2, 1, 1, 0)
    assert q["interventions"] == 1 and q["challenged"] == 0 and q["holds"] == 0
    assert q["elapsed_s"] >= 0 and "cache_read" in q


def test_the_config_hash_moves_with_behaviour_and_not_with_identity(make_routine):
    import yaml

    d = make_routine(slug="hashed")
    cfg, _ = load_routine(d)
    before = runrecord.config_hash(cfg)
    raw = yaml.safe_load((d / "routine.yaml").read_text())
    (d / "routine.yaml").write_text(yaml.safe_dump({**raw, "description": "renamed",
                                                    "tags": ["x"]}))
    assert runrecord.config_hash(load_routine(d)[0]) == before        # identity: no change
    (d / "routine.yaml").write_text(yaml.safe_dump(
        {**raw, "budgets": {**raw["budgets"], "max_turns": 99}}))
    assert runrecord.config_hash(load_routine(d)[0]) != before        # behaviour: a change


def test_when_a_routine_runs_is_not_how_it_behaves(make_routine):
    """0.398.0 excluded `schedule` and `retention` — YAML keys, not the field names the dump
    carries (`cron`, `tz`, `keep_runs`) — so a cron edit read as a behaviour change."""
    import yaml

    d = make_routine(slug="clocked")
    before = runrecord.config_hash(load_routine(d)[0])
    raw = yaml.safe_load((d / "routine.yaml").read_text())
    (d / "routine.yaml").write_text(yaml.safe_dump({
        **raw, "schedule": {"cron": "17 3 * * 2", "tz": "Etc/UTC"},
        "retention": {"keep_runs": 7}, "improve": False}))
    assert runrecord.config_hash(load_routine(d)[0]) == before


def test_every_config_field_is_decided():
    """A field in neither set would be silently left out of the hash; in both, contradictory."""
    from rsched.config.routine import RoutineConfig

    fields = set(RoutineConfig.model_fields)
    assert fields == runrecord.BEHAVIOUR | runrecord.NOT_BEHAVIOUR, (
        f"undecided: {sorted(fields - runrecord.BEHAVIOUR - runrecord.NOT_BEHAVIOUR)}")
    assert not runrecord.BEHAVIOUR & runrecord.NOT_BEHAVIOUR


def test_a_rule_revision_moves_only_that_rules_hash(tmp_path):
    (tmp_path / "a.md").write_text("# rule: a — one\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("# rule: b — two\n", encoding="utf-8")
    before = runrecord.rule_hashes(tmp_path, ["a", "b", "gone"])
    (tmp_path / "b.md").write_text("# rule: b — revised\n", encoding="utf-8")
    after = runrecord.rule_hashes(tmp_path, ["a", "b", "gone"])
    assert before["a"] == after["a"] and before["b"] != after["b"] and after["gone"] == ""


def test_a_missing_rules_home_raises_instead_of_hashing_every_rule_empty(tmp_path):
    """S4. `rule_hashes` used to take `Path | None` and fall back to `Path(rules_home or "")`,
    which read `./<slug>.md`, failed, and returned "" for EVERY held rule — and "" is exactly
    what `measures/changes/keys.py` reads as "this rule was revised", so the one state the
    default handled wrote a believable WRONG record on the Changes page instead of failing. The
    home is now a required `Path`: absent it, the call raises where the wiring broke, and ""
    keeps its one real meaning, a rule file that is missing."""
    import pytest

    (tmp_path / "there.md").write_text("# rule: there — text\n", encoding="utf-8")
    hashes = runrecord.rule_hashes(tmp_path, ["there", "absent"])
    assert hashes["there"] and hashes["absent"] == ""      # "" means THIS rule is missing

    with pytest.raises(TypeError):
        runrecord.rule_hashes(None, ["there"])             # a missing HOME is not a missing rule


def test_the_fingerprint_reads_the_context_it_is_typed_to_have(tmp_path):
    """S4's other half: `deliberation` and `server.rules_home` are DECLARED fields on
    `RunContext`, so the `getattr` defaults that guarded them could only hide a wiring bug. A
    context missing either now raises at the fingerprint instead of recording a plausible
    wrong one."""
    import pytest

    from rsched.config.routine import RoutineConfig

    (tmp_path / "held.md").write_text("# rule: held — text\n", encoding="utf-8")
    # the REAL config, never a double: `config_hash` is typed to RoutineConfig and calls
    # `model_dump`, and tests/policy/test_double_conformance.py forbids a stand-in that fakes it.
    routine = RoutineConfig(slug="recorded", dir=tmp_path, rules=["held"])
    orch_ref = SimpleNamespace(name="m", endpoint="e", model="id", effort="high")
    ctx = SimpleNamespace(deliberation="high",
                          server=SimpleNamespace(rules_home=tmp_path), routine=routine)
    fp = runrecord.fingerprint(ctx, orch_ref)
    assert fp["deliberation"] == "high" and len(fp["rules"]["held"]) == 10

    broken = SimpleNamespace(deliberation="high", server=SimpleNamespace(), routine=routine)
    with pytest.raises(AttributeError):
        runrecord.fingerprint(broken, orch_ref)


def test_the_quality_counters_survive_a_resume():
    """Run-cumulative like `asks_deferred`: a resumed leg reseeds them from the prior leg's
    status.json, or the newest leg's record — the one the stream's fold keeps — would undercount
    the run."""
    status = {"claims_challenged": 2, "claims_disputed": 1, "holds": 3, "interventions": 4}
    assert prior_counters(status) == status
    assert prior_counters({"holds": True}) == {}                       # a bool is not a count


def test_quality_reads_only_done_when_and_goal_lines(tmp_path):
    (tmp_path / "transcript.jsonl").write_text(
        '{"type": "error", "payload": {"where": "schema"}}\n', encoding="utf-8")
    # A REAL context (F1063), with the counters this readout folds set as the fields they are;
    # the three derived readings stay callables, since what they return IS the subject here.
    ctx = make_ctx(tmp_path, prompt_chars={"harness": 30, "workflow": 5},
        accounting=["d1 met: x", "b1 unmet: y", "g1 distance: far", "d2 not due: none"],
        claims_challenged=1, claims_disputed=0, holds=2, schema_retries=1, interventions=0,
        overhead={"task": 3, "process": 1, "friction": 0, "process_share": 0.25})
    ctx.run_dir = tmp_path
    ctx.usage_total = lambda: {"in": 1, "out": 1, "cached_in": 9, "cache_write": 3}
    ctx.stage_coverage = lambda: {"skipped": ["gather"]}
    ctx.elapsed_total_s = lambda: 12.7
    assert runrecord.quality(ctx) == {
        "owed": 3, "met": 1, "unmet": 1, "not_due": 1, "stages_skipped": 1, "challenged": 1,
        "disputed": 0, "holds": 2, "schema_retries": 1, "interventions": 0, "elapsed_s": 12,
        "cache_read": 9, "cache_write": 3, "frictions": {"schema": 1},
        "prompt_chars": {"harness": 30, "workflow": 5},
        "overhead": {"task": 3, "process": 1, "friction": 0, "process_share": 0.25}}
