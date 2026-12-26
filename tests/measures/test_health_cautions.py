"""The cautions of a routine's health payload: how often each rule assist fired and was heeded, read
from a store a person or a run may have broken by hand."""

import json

from helpers import tmp_server
from rsched.measures.health_cautions import cautions


def test_a_hand_broken_assist_tally_reads_as_nothing_instead_of_breaking_the_page(tmp_path):
    """The cautions ride the routine page's payload, so a tally that is no number shows nothing and
    leaves the rest of the page standing."""
    server = tmp_server(tmp_path)
    d = server.routines_home / "r"
    (d / "state").mkdir(parents=True)
    (d / "state" / "assists.json").write_text(
        json.dumps({"x:pre-action": "lots", "y:observation": {"fires": 2}}), encoding="utf-8")
    rows = [(r["key"], r["fires"]) for r in cautions(server, d)["assists"]]
    assert rows == [("y:observation", 2), ("x:pre-action", 0)]
