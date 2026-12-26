"""The catalog of a home: each routine's config, its open questions and its runs, for a whole home
or for the one routine a page names."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
import yaml

from helpers import routine_yaml, tmp_server
from rsched.config import load_routine
from rsched.core.ids import run_ts
from rsched.core.paths import atomic_write_json, read_json
from rsched.runs import registry
from rsched.scheduling import firetimes
from run_builders import mk_run

BERLIN = ZoneInfo("Europe/Berlin")


def _run(routine_dir, ts, state, summary=""):
    return mk_run(routine_dir, ts, state, pid=999999, usage={"in": 5, "out": 2}, summary=summary)


def test_a_scan_lists_every_routine_and_nothing_else(make_routine, tmp_path):
    """A hidden directory and one with no routine.yaml are no routines. One whose file does not
    parse is listed, switched off, with what is wrong: hidden, nobody would repair it.
    """
    d = make_routine(slug="alpha")
    make_routine(slug="beta")
    (tmp_path / "routines" / ".scratch-x").mkdir()
    (tmp_path / "routines" / "not-a-routine").mkdir()
    (tmp_path / "routines" / "broken").mkdir()
    (tmp_path / "routines" / "broken" / "routine.yaml").write_text(":::not yaml{{{")
    _run(d, "20260706-070000", "finished", "did the thing")
    _run(d, "20260707-070000", "running")

    catalog = registry.scan(tmp_server(tmp_path, create=False))
    assert set(catalog) == {"alpha", "beta", "broken"}
    assert catalog["broken"].cfg.enabled is False and catalog["broken"].problems
    alpha = catalog["alpha"]
    assert [r.ts for r in alpha.runs] == ["20260707-070000", "20260706-070000"]
    assert alpha.active_run and alpha.active_run.state == "running"
    assert alpha.runs[1].summary == "did the thing"


def test_one_routines_entry_is_the_one_a_scan_gives(make_routine, tmp_path):
    """A page about one routine reads one directory, and must agree with the whole catalog, on
    an unloadable routine too.
    """
    d = make_routine(slug="alpha")
    make_routine(slug="beta")
    (tmp_path / "routines" / "broken").mkdir()
    (tmp_path / "routines" / "broken" / "routine.yaml").write_text(":::not yaml{{{")
    _run(d, "20260706-070000", "finished", "did the thing")
    server = tmp_server(tmp_path, create=False)
    catalog = registry.scan(server)

    for slug in ("alpha", "beta", "broken"):
        one = registry.info(server, server.routines_home, slug)
        assert one is not None and one.cfg.slug == catalog[slug].cfg.slug
        assert one.problems == catalog[slug].problems
        assert [r.ts for r in one.runs] == [r.ts for r in catalog[slug].runs]
        assert one.cfg.enabled == catalog[slug].cfg.enabled
    assert registry.info(server, server.routines_home, "nobody") is None


@pytest.mark.parametrize("hostile", ["..", "../..", ".control", "Alpha/../alpha"])
def test_a_name_that_is_no_slug_is_never_joined_onto_a_path(tmp_path, make_routine, hostile):
    """The name comes from a URL segment, and `home / name` could be walked out of the home."""
    make_routine(slug="alpha")
    server = tmp_server(tmp_path, create=False)
    (tmp_path / "routine.yaml").write_text("slug: escaped\n", encoding="utf-8")
    assert registry.info(server, server.routines_home, hostile) is None


def test_a_routine_is_found_by_the_slug_in_its_file(tmp_path, make_routine):
    """A file whose slug disagrees with its directory is a reported problem, not a refusal, and
    the catalog lists it under the name in the FILE.
    """
    d = make_routine(slug="alpha")
    cfg = {**routine_yaml(d), "slug": "renamed"}
    (d / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    server = tmp_server(tmp_path, create=False)
    assert registry.info(server, server.routines_home, "alpha") is None
    found = registry.info(server, server.routines_home, "renamed")
    assert found is not None and found.cfg.dir == d


@pytest.mark.parametrize(("declared", "read"), [
    ({"final": True}, True), ({"final": False}, False), ({}, None), ({"final": "yes"}, None)])
def test_whether_a_reply_ended_its_conversation_has_three_answers(make_routine, declared, read):
    """`final` is a reply's own word that it delivered what was asked. A routine run says nothing,
    and nothing is not False. A junk value is no declaration either: read for its truth, it would
    offer a playbook on a conversation that never ended."""
    d = make_routine(slug="declared")
    status = _run(d, "20260706-070000", "finished", "a reply") / "status.json"
    atomic_write_json(status, {**read_json(status), **declared})
    (run,) = registry.run_index(d, "declared")
    assert run.final is read


@pytest.mark.parametrize(("moment", "ts"), [
    (datetime(2026, 7, 15, 3, 0, 3, tzinfo=BERLIN), "20260715-010003"),
    (datetime(2026, 1, 2, 12, 0, 0, tzinfo=UTC), "20260102-120000"),
])
def test_a_run_is_named_in_utc_whatever_the_zone_and_read_back_so(moment, ts):
    assert run_ts(moment) == ts
    assert registry.parse_run_ts(ts) == moment
    assert registry.parse_run_ts(ts).tzinfo is UTC


def test_a_name_that_is_no_run_ts_is_no_moment():
    assert registry.parse_run_ts("not-a-ts") is None


def test_a_routine_fires_next_on_its_own_cron_unless_it_is_switched_off(make_routine):
    d = make_routine(slug="cronny")
    cfg, _ = load_routine(d)  # Mondays at 07:00, in Berlin
    tuesday = datetime(2026, 7, 7, 12, 0, tzinfo=BERLIN)
    nf = firetimes.next_fire(cfg, tuesday)
    assert nf == datetime(2026, 7, 13, 7, 0, tzinfo=BERLIN)
    cfg.enabled = False
    assert firetimes.next_fire(cfg, tuesday) is None
