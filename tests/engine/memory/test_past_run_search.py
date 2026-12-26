"""`memory_read` with `args` alone searches what the routine's own past runs did and said, over an
index kept beside the runs that follows their transcripts."""

from __future__ import annotations

import json

from helpers import server_for
from rsched.engine.loop.runtime import run_routine
from rsched.engine.memory import runsearch
from rsched.engine.observations.render import format_observation
from rsched.runs.transcript import read_events
from scripted_endpoint import finish


def _say(text: str) -> dict:
    return {"say": text, "kind": "read_file", "path": "main.md"}


def test_a_later_run_finds_what_an_earlier_run_saw(make_routine, scripted):
    """The hit names the run; the searching run is not among the ones searched."""
    d = make_routine(slug="searcher")
    search = {"say": "Has an earlier run met this?", "kind": "memory_read",
              "args": ["quasar", "refused"]}
    for ts, first in (("20261101-070000", _say("The quasar endpoint refused the token.")),
                      ("20261102-070000", _say("A quiet first look.")),
                      ("20261103-070000", search)):
        scripted([first, finish(summary="done")])
        run_routine(d, server_for(d), run_ts=ts)
    events, _ = read_events(d / "runs" / "20261103-070000" / "transcript.jsonl")
    obs = next(e["payload"] for e in events if e["type"] == "observation")
    assert obs["runs"] == 2
    assert {hit["run"] for hit in obs["hits"]} == {"20261101-070000"}
    text = format_observation(obs)
    assert text.startswith("OBSERVATION (memory_read search 'quasar refused' over 2 past runs")
    assert "«quasar»" in text
    assert (d / "runs" / runsearch.INDEX_NAME).is_file()


def _transcript(run, **event) -> None:
    run.mkdir(parents=True, exist_ok=True)
    (run / "transcript.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")


def test_no_run_with_every_word_broadens_to_any_and_says_so(tmp_path):
    """A search that found nothing says that too, rather than printing an empty list."""
    _transcript(tmp_path / "runs" / "20261101-070000", type="assistant_action", turn=1,
                payload={"kind": "read_file", "say": "the gizmo answered slowly", "path": "x"})
    hit = runsearch.search(tmp_path, "20261121-000000", "gizmo nonexistentword")
    assert hit["broadened"] is True and hit["hits"][0]["run"] == "20261101-070000"
    assert "match ANY of them" in runsearch.render(hit)
    miss = runsearch.search(tmp_path, "20261121-000000", "zzz")
    assert "no past run of this routine matched" in runsearch.render(miss)


def test_a_routine_that_never_ran_has_no_hits_and_no_error(tmp_path):
    """The first run may search, and there is nothing to index yet."""
    assert runsearch.search(tmp_path, "20261121-000000", "gizmo") == {
        "kind": "memory_read", "search": "gizmo", "runs": 0, "hits": []}


def test_the_index_follows_the_transcripts(tmp_path):
    """One that changed is read again, and a pruned run leaves the index."""
    run = tmp_path / "runs" / "20261101-070000"
    _transcript(run, type="finish", payload={"summary": "quiet"})
    assert not runsearch.search(tmp_path, "x", "zebra")["hits"]
    _transcript(run, type="finish", payload={"summary": "a zebra turned up"})
    assert runsearch.search(tmp_path, "x", "zebra")["hits"]
    (run / "transcript.jsonl").unlink()
    run.rmdir()
    assert runsearch.search(tmp_path, "x", "zebra")["runs"] == 0
