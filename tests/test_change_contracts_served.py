"""The change contracts as the console READS them: `GET /api/changes/{slug}` carries a routine's contracts beside its general changes. Its own module rather than a section of `test_change_contracts.py`, which holds the writer and the scorer and sits at the house size bar — and the subjects really are two: what the scorer computes, and whether the surface that answers "what did this change do" actually serves it. A scorer nothing calls is a latent layer, so this is the test that would fail if the wiring were removed."""

from __future__ import annotations

import json

from helpers import measured_run, write_usage_stream
from rsched import changecontracts
from rsched.readmodels import memo

SLUG = "scheduler-builder"


def _declaring_routine(tmp_path, *, change: str):
    """A routine with two measured runs and ONE contract whose stamp sits between them."""
    home = tmp_path / "routines"
    (home / SLUG).mkdir(parents=True, exist_ok=True)
    (home / SLUG / "routine.yaml").write_text(f"slug: {SLUG}\n", encoding="utf-8")
    write_usage_stream(home, [measured_run(n, slug=SLUG) for n in (1, 2)])
    path = changecontracts.contract_path(home / SLUG)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": "2026-10-01T12:00:00+00:00", "change": change,
                             "component": "rsched", "targets": ["friction:edit_miss"],
                             "direction": "down", "runs": 2, "rollback": "dec0de"}) + "\n")
    memo.reset()
    return home


def test_the_route_serves_a_routines_contracts_beside_its_general_changes(api_client):
    c, tmp = api_client
    _declaring_routine(tmp, change="feed")

    served = c.get(f"/api/changes/{SLUG}").json()

    assert [row["change"] for row in served["contracts"]["contracts"]] == ["feed"]
    assert "changes" in served, "beside the general reading, never instead of it"


def test_a_routine_that_declared_nothing_serves_an_empty_list_rather_than_no_key(api_client,
                                                                                 make_routine):
    """Absence and silence have to read differently: a reader of this payload must be able to
    tell "this routine declared no contracts" from "this build does not serve them"."""
    c, _tmp = api_client
    make_routine(slug="quiet")

    served = c.get("/api/changes/quiet").json()

    assert served["contracts"]["contracts"] == []
    assert served["contracts"]["malformed"] == 0
