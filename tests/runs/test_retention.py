"""Retention over a routine's runs: the oldest are deleted, older transcripts are compressed and stay
readable, and a run still alive is never touched."""

from __future__ import annotations

from rsched.runs import retention
from rsched.runs.transcript import read_events
from run_builders import mk_run


def _runs(routine_dir, *days: int, state: str = "finished") -> None:
    for day in days:
        mk_run(routine_dir, f"202607{day:02}-070000", state, transcript=[{"type": "header"}])


def _kept(routine_dir) -> list[int]:
    return sorted(int(run.name[6:8]) for run in (routine_dir / "runs").iterdir())


def test_the_oldest_runs_go_and_an_older_transcript_is_compressed(make_routine):
    """The five newest keep a plain transcript; what is kept beyond them reads the same."""
    d = make_routine(slug="retain")
    _runs(d, *range(1, 9))
    retention.apply_retention(d, "retain", keep_runs=6)
    assert _kept(d) == [3, 4, 5, 6, 7, 8]
    plain = {int(p.parent.name[6:8]) for p in d.glob("runs/*/transcript.jsonl")}
    assert plain == {4, 5, 6, 7, 8}
    rotated = d / "runs" / "20260703-070000" / "transcript.jsonl"
    assert rotated.with_suffix(".jsonl.gz").exists()
    assert [e["type"] for e in read_events(rotated)[0]] == ["header"]


def test_a_run_still_alive_is_neither_deleted_nor_compressed(make_routine):
    """A resumed run can be the oldest one there is."""
    d = make_routine(slug="alive")
    _runs(d, *range(3, 9))
    _runs(d, 1, 2, state="running")
    retention.apply_retention(d, "alive", keep_runs=7)
    assert _kept(d) == [1, 2, 3, 4, 5, 6, 7, 8]
    assert not list(d.glob("runs/2026070[12]-070000/*.gz"))
