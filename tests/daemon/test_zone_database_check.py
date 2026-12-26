"""The checklist's look at the zone database: in a container whose local-time mount landed on the
database's UTC entry, everything that asks for UTC by name gets the host's local time.
"""

from datetime import timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from helpers import tmp_server
from rsched.daemon import postdeploy_probe
from rsched.daemon.postdeploy import FAIL, NOTE, PASS, zone_database

INTACT = timezone(timedelta())


def _holding(zone):
    """A lookup that answers every name with `zone`, as the damaged database does for UTC's."""
    return lambda _name: zone


def _line(zone) -> str:
    return zone_database(postdeploy_probe.utc_offsets(_holding(zone))).line()


def test_an_intact_database_passes():
    assert _line(INTACT) == (
        "PASS  zone-database         `UTC` and `Etc/UTC` mean UTC here, in January and in July")


def test_a_host_zone_in_place_of_utc_fails_naming_cause_and_remedy():
    assert _line(ZoneInfo("Europe/Berlin")) == (
        "FAIL  zone-database         `UTC` reads +01:00 in January and +02:00 in July; "
        "`Etc/UTC` reads +01:00 in January and +02:00 in July — the local-time bind mount "
        "landed on the zone database's own UTC entry, so whatever asks for UTC by name in this "
        "container gets the host's local time. Rebuild the images and recreate the containers: "
        'deploy/DOCKER.md, "Local time"')


def test_a_host_zone_that_is_utc_for_half_the_year_still_fails():
    assert "reads +00:00 in January and +01:00 in July" in _line(ZoneInfo("Europe/London"))


def test_an_offset_west_of_utc_with_minutes_is_written_as_people_write_it():
    assert "reads -03:30 in January and -02:30 in July" in _line(ZoneInfo("America/St_Johns"))


def test_a_database_without_the_entry_is_a_note_and_never_a_pass():
    def missing(name):
        raise ZoneInfoNotFoundError(name)

    check = zone_database(postdeploy_probe.utc_offsets(missing))

    assert check.verdict == NOTE
    assert "`UTC` and no `Etc/UTC`" in check.detail


@pytest.mark.parametrize(("zone", "verdict"), [(INTACT, PASS), (ZoneInfo("Europe/Berlin"), FAIL)])
def test_the_checklist_carries_the_verdict(tmp_path, monkeypatch, zone, verdict):
    """Through `run_checks`, which the typed command and the daemon's boot both use."""
    offsets = postdeploy_probe.utc_offsets(_holding(zone))
    monkeypatch.setattr(postdeploy_probe, "utc_offsets", lambda: offsets)
    monkeypatch.setattr(postdeploy_probe, "read_status", lambda url, token: ({}, ""))

    checks, _ = postdeploy_probe.run_checks(tmp_server(tmp_path), "http://127.0.0.1:1", "test",
                                            wait_s=0)

    assert [c.verdict for c in checks if c.name == "zone-database"] == [verdict]
