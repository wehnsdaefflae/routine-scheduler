"""D259 item 1: the ENGINE records what a run produced, and the model never declares it. The
collector's own rules are pinned here — what each of its three passes finds, that a util's or a
script's write counts because the pass is an mtime reading rather than a transcript one, that a
file written outside the routine's own folder is KEPT and marked, that the engine's own records
under the run dir are not product, and that the footer and the `status.json` key are the one
reading the close-out took. The last two tests here are the whole close-out through a real run;
the run page's links are pinned in tests/ui/run/test_deliverables_card.py.
"""

from __future__ import annotations

import json
from pathlib import Path

from helpers import run_context, server_for
from rsched.core.paths import read_json
from rsched.engine.finish import deliverables
from rsched.engine.loop import status_snapshot

TS = "20260101-000000"
#: Comfortably after TS, so a file stamped with it is one this run produced.
AFTER = 1800000000.0
#: Comfortably before TS, so a file stamped with it was already there.
BEFORE = 1000000000.0


def _ctx(make_routine, **fields):
    d = make_routine(slug="dlv")
    return run_context(d, TS, server=server_for(d), **fields)


def _file(path: Path, text: str = "x", *, mtime: float = AFTER) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    import os

    os.utime(path, (mtime, mtime))
    return path


def _transcript(run_dir: Path, *writes: str) -> None:
    """A transcript whose observations say the run's file actions wrote these paths."""
    rows = [{"type": "header", "run_id": f"dlv:{TS}"}]
    rows += [{"type": "observation", "payload": {"kind": "write_file", "path": p, "bytes": 1}}
             for p in writes]
    (run_dir / "transcript.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_a_file_under_artifacts_is_a_deliverable_whoever_wrote_it(make_routine):
    """The first pass is an MTIME reading of the deliverable dirs, not a transcript one, which
    is the whole reason the engine collects instead of asking: this file has no observation
    naming it — the way a util's or a script's write has none — and is still found, with its
    size and its kind."""
    ctx = _ctx(make_routine)
    _file(ctx.routine.dir / "artifacts" / "report.md", "hello")
    _transcript(ctx.run_dir)

    rows = deliverables.collect(ctx)

    assert rows == [{"path": "artifacts/report.md", "size": 5, "kind": "artifact"}]


def test_all_three_deliverable_dirs_count_and_intermediates_do_not(make_routine):
    """`artifacts/`, `reports/` and `output/` are the deliverable dirs, and a build directory
    under one of them holds intermediates a reader would never be handed."""
    ctx = _ctx(make_routine)
    _file(ctx.routine.dir / "artifacts" / "a.md")
    _file(ctx.routine.dir / "reports" / "b.pdf")
    _file(ctx.routine.dir / "output" / "c.html")
    _file(ctx.routine.dir / "artifacts" / "build" / "page-1.png")
    _file(ctx.routine.dir / "artifacts" / ".cache" / "d.bin")
    _transcript(ctx.run_dir)

    assert [r["path"] for r in deliverables.collect(ctx)] == [
        "artifacts/a.md", "output/c.html", "reports/b.pdf"]


def test_a_file_that_predates_the_run_is_not_this_runs_output(make_routine):
    """The floor is the run's own start, so a deliverable an EARLIER run left in the same
    folder is not claimed by this one — without the floor every run would report every
    artifact the routine ever produced."""
    ctx = _ctx(make_routine)
    _file(ctx.routine.dir / "artifacts" / "old.md", mtime=BEFORE)
    _file(ctx.routine.dir / "artifacts" / "new.md")
    _transcript(ctx.run_dir)

    assert [r["path"] for r in deliverables.collect(ctx)] == ["artifacts/new.md"]


def test_a_childs_hand_back_is_marked_as_one(make_routine):
    """A child hands work back by its `artifacts/` being copied into the parent's under
    `from-<noun>-<key>` (engine/children/child.py), so the parent's own first pass already finds it and
    it needs no pass of its own — but it says WHERE it came from."""
    ctx = _ctx(make_routine)
    _file(ctx.routine.dir / "artifacts" / "from-sub-1" / "handed.md")
    _transcript(ctx.run_dir)

    rows = deliverables.collect(ctx)

    assert [(r["path"], r["kind"]) for r in rows] == [
        ("artifacts/from-sub-1/handed.md", "handback")]


def test_the_engines_own_records_under_the_run_dir_are_not_product(make_routine):
    """The second pass reaches the run's own folder, where a script may write its output beside
    the transcript — so every record the engine and the daemon keep there is excluded by name,
    and a file the run really wrote is still found."""
    ctx = _ctx(make_routine)
    for name in ("status.json", "result.md", "control.json", "control-applied.json",
                 "gate.json", "gate-stderr.txt", "sigkill-retry.json", "notes.md"):
        _file(ctx.run_dir / name)
    _file(ctx.run_dir / "outputs" / "t1-util.out")
    _file(ctx.run_dir / "history" / "pass-1.md")
    _file(ctx.run_dir / "sub" / "1" / "artifacts" / "childs.md")
    _file(ctx.run_dir / "table.csv", "a,b")
    _transcript(ctx.run_dir)

    rows = deliverables.collect(ctx)

    assert rows == [{"path": f"runs/{TS}/table.csv", "size": 3, "kind": "run-file"}]


def test_a_file_written_outside_the_routines_own_folder_says_so(make_routine, tmp_path):
    """The operator's clause: such a file is KEPT and marked rather than dropped, because
    where a run wrote outside its own folder is the one fact about a deliverable a reader
    cannot recover from the path. It comes from the file-action pass, the only one that
    reaches beyond the two trees."""
    ctx = _ctx(make_routine)
    elsewhere = _file(tmp_path / "elsewhere" / "leaked.md", "out")
    _transcript(ctx.run_dir, str(elsewhere))

    rows = deliverables.collect(ctx)

    assert rows == [{"path": str(elsewhere), "size": 3, "kind": "outside"}]
    assert "written outside its own folder" in deliverables.footer(rows)


def test_a_recorded_write_is_one_row_under_the_kind_that_says_what_it_is(make_routine):
    """A write into `artifacts/` is found by the first pass AND recorded by the file-action
    pass; it must be ONE row, keeping the kind that says it is a deliverable rather than being
    re-listed as a plain run file."""
    ctx = _ctx(make_routine)
    _file(ctx.routine.dir / "artifacts" / "both.md", "yz")
    _transcript(ctx.run_dir, "artifacts/both.md")

    assert deliverables.collect(ctx) == [
        {"path": "artifacts/both.md", "size": 2, "kind": "artifact"}]


def test_a_path_that_no_longer_exists_is_not_listed(make_routine):
    """The list is what the run LEFT BEHIND: a file written and then deleted is absent rather
    than a row pointing at nothing (the module docstring states this limit)."""
    ctx = _ctx(make_routine)
    _transcript(ctx.run_dir, "artifacts/gone.md")

    assert deliverables.collect(ctx) == []


def test_a_subrun_collects_nothing_of_its_own(make_routine):
    """A child reports through its parent's transcript and its files reach the parent as a
    hand-back, so the collection belongs to the root run alone."""
    ctx = _ctx(make_routine, depth=1)
    _file(ctx.routine.dir / "artifacts" / "childs.md")
    _transcript(ctx.run_dir)

    assert deliverables.collect(ctx) == []


def test_the_footer_is_empty_for_a_run_that_produced_nothing(make_routine):
    """Nothing is appended to `result.md` when there is nothing to append — a heading over an
    empty list teaches a reader to skip the one place the output is named."""
    assert deliverables.footer([]) == ""


def test_the_footer_names_every_row_with_a_size_a_reader_reads(make_routine):
    """The footer is the `result.md` half of the record: one line per file, its path backticked
    and its size in the units a person thinks in."""
    rows = [{"path": "artifacts/report.md", "size": 2048, "kind": "artifact"},
            {"path": "/srv/elsewhere/leaked.md", "size": 12, "kind": "outside"}]

    text = deliverables.footer(rows)

    assert text.startswith("\n## Deliverables\n")
    assert "- `artifacts/report.md` — 2.0 KB\n" in text
    assert "- `/srv/elsewhere/leaked.md` — 12 B · written outside its own folder\n" in text


def test_a_live_runs_status_carries_no_deliverables_key_at_all(make_routine):
    """The absent-key convention every optional field in the snapshot follows: the question
    "what did it produce" has an answer only once the run has ended, and an always-present
    empty list would claim it was asked and answered."""
    ctx = _ctx(make_routine)
    _file(ctx.routine.dir / "artifacts" / "report.md")

    status_snapshot.write(ctx)

    assert "deliverables" not in read_json(ctx.run_dir / "status.json")


def test_the_collected_list_reaches_status_json_once_the_run_has_collected(make_routine):
    """The close-out collects once and both surfaces read THAT reading, so the footer and the
    status file cannot disagree about what the run produced."""
    ctx = _ctx(make_routine)
    _file(ctx.routine.dir / "artifacts" / "report.md", "hello")
    _transcript(ctx.run_dir)

    rows = deliverables.collect(ctx)
    status_snapshot.write(ctx)

    assert read_json(ctx.run_dir / "status.json")["deliverables"] == rows


def test_a_real_runs_close_out_records_what_it_wrote_in_both_surfaces(make_routine, scripted):
    """The wiring, through a whole run: a run that writes a file ends with that file named in
    `result.md`'s footer AND in `status.json`, from the one collection the close-out took. The
    model's own summary is untouched above the footer — the engine appends to what the run
    said rather than replacing it."""
    from rsched.engine.loop.runtime import run_routine
    from scripted_endpoint import finish
    from scripted_endpoint import write_file as write_action

    d = make_routine(slug="dlvrun")
    scripted([write_action("artifacts/report.md", content="hello"),
              finish("ok", "wrote the report")])

    status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "ok"
    result = (run_dir / "result.md").read_text(encoding="utf-8")
    assert result.startswith("wrote the report")
    assert "## Deliverables" in result
    assert "- `artifacts/report.md` — 5 B" in result
    assert read_json(run_dir / "status.json")["deliverables"] == [
        {"path": "artifacts/report.md", "size": 5, "kind": "artifact"}]


def test_a_real_run_that_produced_nothing_gets_no_footer_and_no_key(make_routine, scripted):
    """The other half of the absent-key convention, through the same path: a run that produced
    no file leaves `result.md` exactly as the model wrote it and `status.json` without the
    key — so the record's presence always means something was produced."""
    from rsched.engine.loop.runtime import run_routine
    from scripted_endpoint import finish
    from scripted_endpoint import util as util_action

    d = make_routine(slug="dlvnone")
    # a turn that writes nothing, then the finish: the engine takes one turn before an
    # authored ending, so a one-reply script runs the endpoint out of replies
    scripted([util_action("nope"), finish("ok", "nothing was due")])

    status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "ok"
    # the model's summary and NOTHING appended by the deliverables footer — the one extra line
    # is the recipe verdict every routine finish owes, which rides the summary itself (D200)
    from scripted_endpoint import NULL_VERDICT
    written = (run_dir / "result.md").read_text(encoding="utf-8")
    assert written == f"nothing was due\n{NULL_VERDICT}\n"
    assert "deliverables" not in read_json(run_dir / "status.json")
