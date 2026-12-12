"""The cautions half of the health payload (readmodels/health_cautions), after its split."""

import json

from rsched.config import ServerConfig
from rsched.readmodels.health_cautions import cautions


def test_a_hand_broken_assist_tally_reads_as_nothing_instead_of_breaking_the_page(tmp_path):
    """`cautions` rides the routine page's health payload and promises that a hand-broken store
    shows nothing rather than a broken page; a tally that is not a number raised in `int()`
    and took the whole payload down with it."""
    server = ServerConfig()
    server.routines_home = tmp_path / "routines"
    server.libraries_home = tmp_path / "library"
    d = server.routines_home / "r"
    (d / "state").mkdir(parents=True)
    (d / "state" / "assists.json").write_text(
        json.dumps({"x:pre-action": "lots", "y:observation": {"fires": 2}}), encoding="utf-8")
    rows = [(r["key"], r["fires"]) for r in cautions(server, d)["assists"]]
    assert rows == [("y:observation", 2), ("x:pre-action", 0)]


def test_the_split_left_one_home_for_the_cautions_reader(tmp_path):
    """The seam is only worth its line if there is ONE reader of these two stores: a module that
    kept a copy — or a re-export easing the move — is how the next change edits the dead one.
    """
    import rsched.readmodels.run_health as rh

    assert not hasattr(rh, "cautions"), \
        "run_health still answers `cautions` — the split left a second name for one reader"
