"""What a change says about itself before its runs exist, and the verdict it is then scored with: the
one validator at the write, the targets read from three closed vocabularies, and a claim scored
only on the runs of its own version. The last case scores contracts built from real releases."""

from __future__ import annotations

import json

import pytest

from health_rows import write_health
from helpers import measured_run, write_usage_stream
from rsched.core import memo
from rsched.measures.changes import contract_record, contracts

SLUG = "scheduler-builder"


def _home(tmp_path, runs, slug=SLUG):
    home = tmp_path / "routines"
    (home / slug).mkdir(parents=True, exist_ok=True)
    (home / slug / "routine.yaml").write_text(f"slug: {slug}\n", encoding="utf-8")
    write_usage_stream(home, runs)
    memo.reset()
    return home


def _file_contract(home, ts, **fields):
    """A contract row at a chosen stamp, which the scoring tests need to sit between two runs."""
    record = {"ts": ts, "change": "c0ffee", "component": "rsched", "targets": ["friction:edit_miss"],
              "direction": "down", "runs": 2, "rollback": "dec0de", **fields}
    path = contract_record.contract_path(home / SLUG)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    memo.reset()
    return record


def test_the_writer_appends_a_stamped_row_to_the_routines_own_state_file(tmp_path):
    """One row per change, never a rewrite of the ones before it."""
    d = tmp_path / "scheduler-builder"
    row = contract_record.write_contract(
        d, change="abc1234", component="rsched/readmodels", targets=["friction:edit_miss"],
        direction="down", runs=3, rollback="def5678")
    path = contract_record.contract_path(d)
    assert path == d / "state" / "changes.jsonl"
    assert [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines()] == [row]
    assert row["ts"] and set(row) == {"ts", *contract_record.FIELDS}
    contract_record.write_contract(
        d, change="abc1235", component="rsched", targets=["signal:unmet"],
        direction="down", runs=2, rollback="abc1234")
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.parametrize(("targets", "why"), [
    (["frictions:edit_miss"], "kind must be one of"),
    (["friction:"], "nothing named after"),
    (["friction:not_a_signature"], "is no friction signature"),
    (["health:no_such_event"], "is no health event"),
    (["signal:no_such_signal"], "is no judged signal"),
])
def test_a_target_outside_the_three_vocabularies_is_refused_at_the_write(tmp_path, targets, why):
    """A target nothing measures could never be scored."""
    with pytest.raises(ValueError, match=why):
        contract_record.write_contract(
            tmp_path / "r", change="abc", component="rsched", targets=targets,
            direction="down", runs=2, rollback="def")
    assert not contract_record.contract_path(tmp_path / "r").exists()


def test_every_vocabulary_a_target_may_name_is_accepted(tmp_path):
    """A friction signature, a health event and a judged signal."""
    row = contract_record.write_contract(
        tmp_path / "r", change="abc", component="rsched",
        targets=["friction:unmet:d4", "friction:script:sync", "health:run_failed",
                 "signal:met_rate"],
        direction="up", runs=2, rollback="def")
    assert row["targets"][0] == "friction:unmet:d4"
    assert not contract_record.problem(row)


@pytest.mark.parametrize(("field", "value", "why"), [
    ("direction", "sideways", "direction"),
    ("runs", 1, "runs must be between"),
    ("runs", 99, "runs must be between"),
    ("runs", "3", "runs must be an integer"),
    ("change", "", "change must be a non-empty string"),
    ("rollback", "  ", "rollback must be a non-empty string"),
    ("targets", [], "targets must be a non-empty list"),
    ("targets", "friction:edit_miss", "targets must be a non-empty list"),
])
def test_a_malformed_claim_is_refused_rather_than_coerced(field, value, why):
    """A guessed field would be scored as if its author had meant it."""
    record = {"change": "abc", "component": "rsched", "targets": ["friction:edit_miss"],
              "direction": "down", "runs": 2, "rollback": "def", field: value}
    assert why in contract_record.problem(record)


def test_problem_names_the_missing_fields_and_refuses_a_non_object():
    """One sentence that says what to add."""
    assert contract_record.problem({"change": "a"}) == (
        "missing component, targets, direction, runs, rollback")
    assert contract_record.problem(["change"]) == "a contract is a JSON object"


def _runs_around(before_frictions, after_frictions, **kw):
    """Two runs before a recipe change and two after it."""
    return [measured_run(1, slug=SLUG, frictions=before_frictions, **kw),
            measured_run(2, slug=SLUG, frictions=before_frictions, **kw),
            measured_run(3, slug=SLUG, recipe="c2", frictions=after_frictions, **kw),
            measured_run(4, slug=SLUG, recipe="c2", frictions=after_frictions, **kw)]


MIDNIGHT = "2026-10-02T12:00:00+02:00"      # after run 2, before run 3


def _scored(home, target="friction:edit_miss"):
    reading = contracts.score(home, SLUG)
    (contract,) = reading["contracts"]
    (row,) = [t for t in contract["targets_scored"] if t["target"] == target]
    return contract, row


def test_a_targeted_signature_gone_after_the_change_is_confirmed(tmp_path):
    """In both runs before, in neither after."""
    home = _home(tmp_path, _runs_around({"edit_miss": 2}, {}))
    _file_contract(home, MIDNIGHT)
    contract, row = _scored(home)
    assert contract["verdict"] == "confirmed" and contract["runs_on_key"] == 2
    assert row["before"] == 1.0 and row["after"] == 0.0 and row["moved"] == "down"
    assert row["runs_before"] == 2 and row["runs_after"] == 2


def test_a_targeted_signature_that_stayed_put_is_no_effect(tmp_path):
    """Fewer times per run is still in every run."""
    home = _home(tmp_path, _runs_around({"edit_miss": 2}, {"edit_miss": 1}))
    _file_contract(home, MIDNIGHT)
    contract, row = _scored(home)
    assert contract["verdict"] == "no_effect" and row["moved"] == ""
    assert (row["before"], row["after"]) == (1.0, 1.0)


def test_a_targeted_signature_that_moved_the_other_way_is_regressed(tmp_path):
    """The claim said down and it went up."""
    home = _home(tmp_path, _runs_around({}, {"edit_miss": 1}))
    _file_contract(home, MIDNIGHT)
    contract, row = _scored(home)
    assert contract["verdict"] == "regressed" and row["moved"] == "up"


def test_too_few_runs_on_the_changed_key_is_underexposed_not_a_soft_no(tmp_path):
    """The claim asked for two runs and has one."""
    runs = _runs_around({"edit_miss": 1}, {})[:3]          # one run only after the change
    home = _home(tmp_path, runs)
    _file_contract(home, MIDNIGHT, runs=2)
    contract, row = _scored(home)
    assert contract["verdict"] == "underexposed" and contract["runs_on_key"] == 1
    assert row["moved"] == "" and row["after"] == 0.0


def test_the_after_side_stops_at_the_changed_key_and_borrows_no_later_version(tmp_path):
    """Runs of the next version are no evidence about this change: a routine edited again before its
    claim had its runs reads underexposed."""
    runs = [measured_run(1, slug=SLUG, frictions={"edit_miss": 1}),
            measured_run(2, slug=SLUG, frictions={"edit_miss": 1}),
            measured_run(3, slug=SLUG, recipe="c2", frictions={}),
            measured_run(4, slug=SLUG, recipe="c3", frictions={}),
            measured_run(5, slug=SLUG, recipe="c3", frictions={})]
    home = _home(tmp_path, runs)
    _file_contract(home, MIDNIGHT, runs=2)
    contract, row = _scored(home)
    assert contract["runs_on_key"] == 1 and row["runs_after"] == 1
    assert contract["verdict"] == "underexposed"


def test_a_run_without_recorded_frictions_leaves_the_claim_unread(tmp_path):
    """Runs that recorded nothing do not confirm that nothing went wrong."""
    home = _home(tmp_path, [measured_run(1, slug=SLUG, frictions={"edit_miss": 1}),
                            measured_run(2, slug=SLUG, frictions={"edit_miss": 1}),
                            measured_run(3, slug=SLUG, recipe="c2"),
                            measured_run(4, slug=SLUG, recipe="c2")])
    _file_contract(home, MIDNIGHT)
    contract, row = _scored(home)
    assert contract["verdict"] == "underexposed"
    assert row["after"] is None and row["runs_after"] == 0


def test_a_claim_about_a_judged_signal_uses_the_general_verdicts_own_thresholds(tmp_path):
    """One ruler per signal, whoever asks."""
    runs = [measured_run(1, slug=SLUG, met=0, owed=2), measured_run(2, slug=SLUG, met=0, owed=2),
            measured_run(3, slug=SLUG, recipe="c2", met=2, owed=2),
            measured_run(4, slug=SLUG, recipe="c2", met=2, owed=2)]
    home = _home(tmp_path, runs)
    _file_contract(home, MIDNIGHT, targets=["signal:unmet"])
    contract, row = _scored(home, "signal:unmet")
    assert contract["verdict"] == "confirmed"
    assert (row["before"], row["after"], row["moved"]) == (2.0, 0.0, "down")


def test_a_signal_whose_move_is_under_its_noise_threshold_reads_no_effect(tmp_path):
    """The number moved, though not past what the general verdict calls an effect either."""
    runs = [measured_run(1, slug=SLUG, met=1, owed=2), measured_run(2, slug=SLUG, met=2, owed=2),
            measured_run(3, slug=SLUG, met=2, owed=2),
            measured_run(4, slug=SLUG, recipe="c2", met=2, owed=2),
            measured_run(5, slug=SLUG, recipe="c2", met=2, owed=2)]
    home = _home(tmp_path, runs)
    _file_contract(home, "2026-10-03T12:00:00+02:00", targets=["signal:unmet"])
    contract, row = _scored(home, "signal:unmet")
    assert contract["verdict"] == "no_effect" and row["moved"] == ""
    assert row["runs_before"] == 3 and round(row["before"], 2) == 0.33 and row["after"] == 0.0


def test_a_cost_signals_own_floor_decides_and_not_the_share_rule(tmp_path):
    """A million tokens more is a real difference of raw numbers; only the signal's own ratio and
    floor say it is no effect, where a friction target's share rule would read it as moved."""
    runs = [measured_run(1, slug=SLUG, volume=4_000_000),
            measured_run(2, slug=SLUG, volume=4_000_000),
            measured_run(3, slug=SLUG, recipe="c2", volume=5_000_000),
            measured_run(4, slug=SLUG, recipe="c2", volume=5_000_000)]
    home = _home(tmp_path, runs)
    _file_contract(home, MIDNIGHT, targets=["signal:volume"], direction="up")
    contract, row = _scored(home, "signal:volume")
    assert (row["before"], row["after"]) == (4_000_000.0, 5_000_000.0)
    assert row["moved"] == "" and contract["verdict"] == "no_effect"


def test_a_health_event_target_is_read_from_the_health_stream(tmp_path):
    """How often the routine filed the event, per run on either side."""
    home = _home(tmp_path, _runs_around({}, {}))
    rows = [{"ts": f"2026-10-0{i}T07:05:00+02:00", "event": "run_failed", "routine": SLUG,
             "run_id": f"{SLUG}:202610{i:02d}-050000", "detail": ""} for i in (1, 2)]
    write_health(home, rows)
    _file_contract(home, MIDNIGHT, targets=["health:run_failed"])
    contract, row = _scored(home, "health:run_failed")
    assert contract["verdict"] == "confirmed"
    assert (row["before"], row["after"]) == (1.0, 0.0)


def test_a_health_event_filed_after_a_reading_reaches_the_next_one(tmp_path):
    """The reading is memoized on every file it reads, so a later event moves the score with no
    other input changing."""
    home = _home(tmp_path, _runs_around({}, {}))
    _file_contract(home, MIDNIGHT, targets=["health:run_failed"])
    _contract, row = _scored(home, "health:run_failed")
    assert (row["before"], row["after"]) == (0.0, 0.0)
    control = home / ".control"
    control.mkdir(parents=True, exist_ok=True)
    (control / "health-events.jsonl").write_text(json.dumps(
        {"ts": "2026-10-01T07:05:00+02:00", "event": "run_failed", "routine": SLUG,
         "run_id": f"{SLUG}:20261001-050000", "detail": ""}) + "\n", encoding="utf-8")
    contract, row = _scored(home, "health:run_failed")
    assert (row["before"], row["after"]) == (0.5, 0.0)
    assert contract["verdict"] == "confirmed"


def test_the_general_verdict_rides_beside_the_targeted_one(tmp_path):
    """Two runs a side say nothing to the rate test, which is why the contract exists."""
    home = _home(tmp_path, _runs_around({"edit_miss": 1}, {}))
    _file_contract(home, MIDNIGHT)
    contract, _row = _scored(home)
    # the rate test cannot say a thing on two runs a side — which is why the contract exists
    assert contract["general"] == "too few runs"
    assert contract["verdict"] == "confirmed"


def test_the_worst_target_decides_the_contracts_verdict(tmp_path):
    """One target confirmed does not hide one that regressed."""
    home = _home(tmp_path, _runs_around({"edit_miss": 1}, {"read_miss": 1}))
    _file_contract(home, MIDNIGHT, targets=["friction:edit_miss", "friction:read_miss"])
    reading = contracts.score(home, SLUG)
    (contract,) = reading["contracts"]
    assert [t["verdict"] for t in contract["targets_scored"]] == ["confirmed", "regressed"]
    assert contract["verdict"] == "regressed"


def test_a_row_that_is_no_contract_is_skipped_and_counted(tmp_path):
    """A bad row costs itself and is not hidden."""
    home = _home(tmp_path, _runs_around({"edit_miss": 1}, {}))
    _file_contract(home, MIDNIGHT)
    _file_contract(home, MIDNIGHT, direction="sideways")
    path = contract_record.contract_path(home / SLUG)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("not json at all\n")
    memo.reset()
    reading = contracts.score(home, SLUG)
    assert len(reading["contracts"]) == 1 and reading["malformed"] == 1
    assert reading["routine"] == SLUG


def test_a_routine_that_declared_nothing_reads_empty(tmp_path):
    """No contracts, not an error."""
    assert contracts.score(_home(tmp_path, _runs_around({}, {})), SLUG) == {
        "routine": SLUG, "contracts": [], "malformed": 0}


#: Real rows of a routine's shipped-releases record: the stamp, the commit and the release. Each
#: `target` is read off what that release said it fixed.
SHIPPED = [
    {"ts": "2026-10-02T07:10:00+02:00",
     "commit": "8d7beb923a6974d7d9f5a53abc81b65268eaea02", "version": "0.374.1",
     "target": "friction:read_miss"},
    {"ts": "2026-10-02T07:10:00+02:00",
     "commit": "d539f1e47036f105a9cf41a44f946dfddd734ec7", "version": "0.374.5",
     "target": "friction:script:candidate_gate"},
    {"ts": "2026-12-05T17:51:26.633053+01:00",
     "commit": "5cdea190", "version": "0.675.0",
     "target": "friction:unmet:d1"},
]


def test_the_scorer_judges_contracts_built_from_real_shipped_releases(tmp_path, monkeypatch):
    """Of three real releases one fixed what it named, one did not, and the newest has no runs after
    it yet; the newest contract leads."""
    home = _home(tmp_path, _runs_around({"script:candidate_gate": 1, "read_miss": 1},
                                        {"read_miss": 1}))
    for row in SHIPPED:
        monkeypatch.setattr(contract_record, "now_iso", lambda ts=row["ts"]: ts)
        contract_record.write_contract(
            home / SLUG, change=row["commit"], component=f"rsched {row['version']}",
            targets=[row["target"]], direction="down", runs=2,
            rollback=SHIPPED[0]["commit"])
    memo.reset()
    reading = contracts.score(home, SLUG)
    assert reading["malformed"] == 0
    verdicts = {c["component"]: c["verdict"] for c in reading["contracts"]}
    assert verdicts == {"rsched 0.374.1": "no_effect", "rsched 0.374.5": "confirmed",
                        "rsched 0.675.0": "underexposed"}
    # newest first, by the real stamps — the December release leads, the two Oct-02 rows follow
    assert [c["component"] for c in reading["contracts"]] == [
        "rsched 0.675.0", "rsched 0.374.1", "rsched 0.374.5"]
    gate = next(c for c in reading["contracts"] if c["component"] == "rsched 0.374.5")
    assert gate["targets_scored"][0]["before"] == 1.0
    assert gate["targets_scored"][0]["after"] == 0.0
    assert gate["change"] == "d539f1e47036f105a9cf41a44f946dfddd734ec7"


def test_a_contract_names_items_only_as_ledger_ids(tmp_path):
    """They are looked up in the index when the change is scored, and other text would match nothing."""
    fields = {"change": "c", "component": "recipe", "targets": ["friction:edit_miss"],
              "direction": "down", "runs": 3, "rollback": "b"}
    assert contract_record.write_contract(tmp_path, **fields, items=["F12", "D3"])["items"] == [
        "F12", "D3"]
    with pytest.raises(ValueError, match="ledger ids"):
        contract_record.write_contract(tmp_path, **fields, items=["finding 12"])
