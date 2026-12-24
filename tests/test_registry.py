"""Derived catalog, run index, cron math, retention."""

import json
import threading
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from helpers import tmp_server
from rsched.config import load_routine
from rsched.core.paths import atomic_write_json
from rsched.runs import registry, retention, runindex
from rsched.runs.transcript import read_events
from rsched.scheduling import firetimes
from run_builders import mk_run

BERLIN = ZoneInfo("Europe/Berlin")


def _mk_run(d, ts, state, summary=""):
    return mk_run(d, ts, state, pid=999999, usage={"in": 5, "out": 2}, summary=summary,
                  transcript=[{"type": "header"}])


def test_info_answers_for_one_dir_exactly_as_scan_does(make_routine, tmp_path):
    """Every per-slug web route wanted ONE routine and scanned a whole home to get it.
    `info` reads the one directory off the same four memos, and must agree with `scan`
    everywhere — including the unloadable routine.yaml that scan reports as disabled."""
    d = make_routine(slug="alpha")
    make_routine(slug="beta")
    (tmp_path / "routines" / "broken").mkdir()
    (tmp_path / "routines" / "broken" / "routine.yaml").write_text(":::not yaml{{{")
    _mk_run(d, "20260706-070000", "finished", "did the thing")
    server = tmp_server(tmp_path, create=False)
    catalog = registry.scan(server)

    for slug in ("alpha", "beta", "broken"):
        one = registry.info(server, server.routines_home, slug)
        assert one is not None and one.cfg.slug == catalog[slug].cfg.slug
        assert one.problems == catalog[slug].problems
        assert [r.ts for r in one.runs] == [r.ts for r in catalog[slug].runs]
        assert one.cfg.enabled == catalog[slug].cfg.enabled
    assert registry.info(server, server.routines_home, "nobody") is None


def test_info_never_joins_a_path_it_was_handed(tmp_path, make_routine):
    """`home / slug` is a path join and the argument arrives from a URL segment, where the
    old dict lookup could not be walked out of. A name that is not a slug takes the full
    scan, which builds every path itself."""
    make_routine(slug="alpha")
    server = tmp_server(tmp_path, create=False)
    (tmp_path / "routine.yaml").write_text("slug: escaped\n")
    for hostile in ("..", "../..", ".control", "Alpha/../alpha"):
        assert registry.info(server, server.routines_home, hostile) is None


def test_info_falls_back_when_the_file_names_a_different_slug(tmp_path, make_routine):
    """A routine.yaml whose slug disagrees with its directory is a reported problem, not a
    refusal, and `scan` keys it by the name in the FILE — so that name must still resolve."""
    import yaml

    d = make_routine(slug="alpha")
    cfg = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    cfg["slug"] = "renamed"
    (d / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    server = tmp_server(tmp_path, create=False)
    assert registry.info(server, server.routines_home, "alpha") is None
    found = registry.info(server, server.routines_home, "renamed")
    assert found is not None and found.cfg.dir == d


def test_scan_catalog(make_routine, tmp_path):
    d = make_routine(slug="alpha")
    make_routine(slug="beta")
    (tmp_path / "routines" / ".scratch-x").mkdir()         # dot dir: hidden
    (tmp_path / "routines" / "not-a-routine").mkdir()      # no routine.yaml: skipped
    (tmp_path / "routines" / "broken").mkdir()
    (tmp_path / "routines" / "broken" / "routine.yaml").write_text(":::not yaml{{{")
    _mk_run(d, "20260706-070000", "finished", "did the thing")
    _mk_run(d, "20260707-070000", "running")

    catalog = registry.scan(tmp_server(tmp_path, create=False))
    assert set(catalog) == {"alpha", "beta", "broken"}
    assert catalog["broken"].cfg.enabled is False and catalog["broken"].problems
    alpha = catalog["alpha"]
    assert [r.ts for r in alpha.runs] == ["20260707-070000", "20260706-070000"]
    assert alpha.active_run and alpha.active_run.state == "running"
    assert alpha.runs[1].summary == "did the thing"


def test_a_replys_final_declaration_is_read_off_its_status(make_routine):
    """D307: `final` is the finish action's own field for a conversation reply — "this reply
    delivered what was asked". run_context writes it to status.json, where nothing read it
    until the playbook offer needed to know a conversation had ENDED. Three values, three
    meanings, and the absent case must stay None rather than becoming False: a routine run and
    a reply that declared itself unfinished are not the same thing."""
    d = make_routine(slug="declared")
    for ts, final in (("20260706-070000", True), ("20260707-070000", False)):
        run = _mk_run(d, ts, "finished", "a reply")
        status = json.loads((run / "status.json").read_text(encoding="utf-8"))
        status["final"] = final
        atomic_write_json(run / "status.json", status)
    _mk_run(d, "20260708-070000", "finished", "a routine run declares nothing")
    runs = {r.ts: r for r in registry.run_index(d, "declared")}
    assert runs["20260706-070000"].final is True
    assert runs["20260707-070000"].final is False
    assert runs["20260708-070000"].final is None


def test_a_non_boolean_final_is_no_declaration_at_all(make_routine):
    """The field is a tri-state read by `is True` / `is False`, so a junk value has to land as
    None. A truthiness read would make the string below mean "this conversation is done" and
    offer a playbook on a conversation that never ended."""
    d = make_routine(slug="junk")
    run = _mk_run(d, "20260706-070000", "finished", "a reply")
    status = json.loads((run / "status.json").read_text(encoding="utf-8"))
    status["final"] = "yes"
    atomic_write_json(run / "status.json", status)
    [info] = registry.run_index(d, "junk")
    assert info.final is None


def test_next_fire(make_routine):
    d = make_routine(slug="cronny")
    cfg, _ = load_routine(d)  # cron "0 7 * * 1" Europe/Berlin
    tue = datetime(2026, 7, 7, 12, 0, tzinfo=BERLIN)  # Tuesday
    nf = firetimes.next_fire(cfg, tue)
    assert nf == datetime(2026, 7, 13, 7, 0, tzinfo=BERLIN)  # next Monday 07:00
    cfg.enabled = False
    assert firetimes.next_fire(cfg, tue) is None


def test_apply_retention(make_routine):
    d = make_routine(slug="retain")
    for i in range(1, 9):  # 8 runs, oldest first
        _mk_run(d, f"2026070{i}-070000", "finished", f"run {i}")
    retention.apply_retention(d, "retain", keep_runs=6)
    left = sorted(p.name for p in (d / "runs").iterdir())
    assert len(left) == 6 and left[0] == "20260703-070000"  # two oldest deleted
    # newest 5 keep plain transcripts; the 6th-newest is gzipped but still readable
    assert (d / "runs" / "20260703-070000" / "transcript.jsonl.gz").exists()
    assert not (d / "runs" / "20260703-070000" / "transcript.jsonl").exists()
    assert (d / "runs" / "20260704-070000" / "transcript.jsonl").exists()
    assert (d / "runs" / "20260708-070000" / "transcript.jsonl").exists()
    events, _ = read_events(d / "runs" / "20260703-070000" / "transcript.jsonl")
    assert events and events[0]["type"] == "header"


def test_retention_spares_alive_runs(make_routine):
    d = make_routine(slug="alive")
    for i in range(1, 4):
        _mk_run(d, f"2026070{i}-070000", "finished")
    _mk_run(d, "20260630-070000", "running")  # oldest but alive
    retention.apply_retention(d, "alive", keep_runs=2)
    assert (d / "runs" / "20260630-070000").exists()


def test_run_ts_is_always_utc():
    from rsched.core.ids import run_ts
    # an aware Berlin time (03:00:03 = 01:00:03 UTC) is recorded in UTC, not server-local
    assert run_ts(datetime(2026, 7, 15, 3, 0, 3, tzinfo=BERLIN)) == "20260715-010003"
    # a plain UTC time is unchanged
    assert run_ts(datetime(2026, 1, 2, 12, 0, 0, tzinfo=UTC)) == "20260102-120000"


def test_parse_run_ts_reads_utc():
    # run-ts is ALWAYS UTC (ids.run_ts) — parsed back as an aware UTC instant
    d = registry.parse_run_ts("20260715-030003")
    assert d is not None and d.utcoffset() == timedelta(0)
    assert (d.year, d.hour, d.minute, d.second) == (2026, 3, 0, 3)
    assert registry.parse_run_ts("not-a-ts") is None


# ---- the stat-validated memo: freshness beats reuse, callers get copies ----------------


def test_scan_memo_freshness_and_isolation(make_routine, tmp_path):
    d = make_routine(slug="memo")
    run_dir = _mk_run(d, "20260707-070000", "running")
    server = tmp_server(tmp_path, create=False)

    first = registry.scan(server)["memo"]
    # returned objects are copies — mutating them must not poison later scans
    first.runs[0].usage["out"] = 999_999
    first.cfg.name = "clobbered"
    again = registry.scan(server)["memo"]
    assert again.runs[0].usage == {"in": 5, "out": 2}
    assert again.cfg.name == "Test memo"

    # an atomic rewrite (tmp+rename, the engine's write path) shows up on the very next scan
    atomic_write_json(run_dir / "status.json",
                      {"run_id": "memo:20260707-070000", "state": "finished",
                       "turn": 9, "usage": {"in": 7, "out": 3}})
    (run_dir / "result.md").write_text("done")
    updated = registry.scan(server)["memo"].runs[0]
    assert (updated.state, updated.turn, updated.summary) == ("finished", 9, "done")


def test_scan_memo_sees_config_and_question_changes(make_routine, tmp_path):
    d = make_routine(slug="memoq")
    server = tmp_server(tmp_path, create=False)
    assert registry.scan(server)["memoq"].open_questions == []

    # a question appears → listed; its answer arrives in inbox/ → flagged answered
    qdir = d / "questions" / "pending"
    qdir.mkdir(parents=True)
    atomic_write_json(qdir / "q-1.json", {"qid": "q-1", "question": "carry on?"})
    assert registry.scan(server)["memoq"].open_questions[0]["qid"] == "q-1"
    atomic_write_json(d / "inbox" / "answer-q-1.json", {"answer": "yes"})
    assert registry.scan(server)["memoq"].open_questions[0]["answered"] is True

    # routine.yaml edited → the catalog reflects it next scan
    raw = (d / "routine.yaml").read_text(encoding="utf-8")
    (d / "routine.yaml").write_text(raw.replace("enabled: true", "enabled: false"),
                                    encoding="utf-8")
    assert registry.scan(server)["memoq"].cfg.enabled is False


def test_scan_memo_sees_the_recipe_appear_and_vanish(make_routine, tmp_path):
    """`load_routine` reports a missing main.md as a problem, so main.md is one of the files
    the config memo is keyed on. Keyed on routine.yaml + tuning.yaml alone, a recipe written
    after the first scan kept reading "no main.md" until an unrelated config edit moved the
    fingerprint — on the routine page, for as long as the daemon lived."""
    d = make_routine(slug="recipe")
    server = tmp_server(tmp_path, create=False)

    def missing() -> list[str]:
        return [p for p in registry.scan(server)["recipe"].problems if "main.md" in p]

    assert missing() == []
    (d / "main.md").unlink()
    assert missing(), "a recipe that vanished must be reported on the next scan"
    (d / "main.md").write_text("# recipe\n", encoding="utf-8")
    assert missing() == [], "…and one that arrived must stop being reported missing"
    assert registry.info(server, server.routines_home, "recipe").problems == \
        registry.scan(server)["recipe"].problems


def test_scan_memo_prunes_deleted_dirs(make_routine, tmp_path):
    """A routine's dir vanishing takes every memo entry behind it, the run memo included. The
    run index is LAZY (F1049), so the scan alone leaves that memo empty and an assertion over it
    would pass without proving anything: `.runs` is read first, which is what puts the entry
    there to be pruned — and `runindex.prune` keys on the ROUTINE dir for exactly that reason,
    so a scan can prune a vanished routine's runs without reading one.
    """
    import shutil as sh

    d = make_routine(slug="gone")
    run = _mk_run(d, "20260707-070000", "finished")
    server = tmp_server(tmp_path, create=False)
    assert [r.ts for r in registry.scan(server)["gone"].runs] == ["20260707-070000"]
    assert str(d) in registry._cfg_memo
    assert str(run) in runindex._run_memo, "reading .runs must memoize the run it read"
    sh.rmtree(d)
    assert "gone" not in registry.scan(server)
    assert str(d) not in registry._cfg_memo
    assert all(not k.startswith(str(d)) for k in runindex._run_memo)


def test_a_burst_of_cold_config_loads_loads_once(make_routine, monkeypatch):
    """`load_config` is on every web REQUEST path, and its memo is cold after every restart.
    Without single-flight each caller in a burst ran its own full load and they starved each
    other under the GIL and the fs-root resolution: 17 concurrent cold `registry.scan()`s of
    this instance's 33 routines cost 6.5 s EACH against 0.293 s for one alone, which is where
    a restart's 340 s `/api/conversations` went (self-audit, 2026-12-11). The leader's load is
    now every waiter's answer.
    """
    d = make_routine(slug="busy")
    registry._cfg_memo.clear()
    entered, release = threading.Event(), threading.Event()
    loads: list[int] = []
    real = registry.load_routine

    def slow_load(path):
        loads.append(1)
        entered.set()
        release.wait(5)
        return real(path)

    monkeypatch.setattr(registry, "load_routine", slow_load)
    out: list[tuple] = []
    threads = [threading.Thread(target=lambda: out.append(registry.load_config(d)))
               for _ in range(6)]
    for t in threads:
        t.start()
    assert entered.wait(5)     # the leader is inside load_routine; the rest queue on its key…
    release.set()              # …and read its entry instead of loading again
    for t in threads:
        t.join(5)
    assert loads == [1]
    assert len(out) == 6 and all(cfg is not None and cfg.slug == "busy" for cfg, _ in out)


def test_prune_survives_a_concurrent_insert(tmp_path):
    """The memos are shared across threads, and the prune filter runs Python between dict
    steps: a thread inserting while it iterated the live dict raised "dictionary changed size
    during iteration" out of a scan. A dict whose iteration inserts mid-way stands in for
    that thread; the prune snapshots the keys in one step and never iterates the live dict."""

    class InsertsWhileIterated(dict):
        def __iter__(self):
            it = super().__iter__()
            first = next(it)
            self[f"{tmp_path}/late"] = "inserted by another thread"
            yield first
            yield from it

    memo = InsertsWhileIterated({f"{tmp_path}/gone": 1, f"{tmp_path}/kept": 2, "/else/x": 3})
    registry._prune(memo, tmp_path, {f"{tmp_path}/kept"})
    assert f"{tmp_path}/gone" not in memo
    assert memo[f"{tmp_path}/kept"] == 2 and memo["/else/x"] == 3
