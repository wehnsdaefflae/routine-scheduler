"""Friendly schedule ↔ cron round-trip and descriptions."""

import pytest

from helpers import routine_yaml
from rsched.config import schedule
from rsched.config.schedule import cron_to_friendly, describe, friendly_to_cron
from rsched.config.timezone import server_tz


@pytest.mark.parametrize(("spec", "cron"), [
    ({"frequency": "manual"}, ""),
    ({"frequency": "hourly", "minute": 15}, "15 * * * *"),
    ({"frequency": "daily", "time": "07:30"}, "30 7 * * *"),
    ({"frequency": "weekly", "time": "08:00", "weekdays": [1]}, "0 8 * * 1"),
    # F347: weekly is a SET of days — "not on weekends" round-trips as a dow list
    ({"frequency": "weekly", "time": "10:00", "weekdays": [1, 2, 3, 4, 5]},
     "0 10 * * 1,2,3,4,5"),
    ({"frequency": "monthly", "time": "06:05", "day": 3}, "5 6 3 * *"),
])
def test_friendly_cron_roundtrip(spec, cron):
    assert friendly_to_cron(spec) == cron
    back = cron_to_friendly(cron)
    assert back["frequency"] == spec["frequency"]
    for k in ("minute", "time", "weekdays", "day"):
        if k in spec:
            assert back[k] == spec[k]


def test_unrecognized_cron_is_custom():
    f = cron_to_friendly("*/5 9-17 * * 1-5")
    assert f["frequency"] == "custom" and f["cron"] == "*/5 9-17 * * 1-5"


def test_custom_is_a_cadence_the_reader_writes():
    """Custom is written as cron and stored as written — the spec cron_to_friendly hands the
    editor for a stored cron comes back through friendly_to_cron unchanged, so a page save never
    rewrites one (it used to be refused as an unknown frequency, a 400 on any save)."""
    assert friendly_to_cron({"frequency": "custom", "cron": "  0 6,14 * * *  "}) == "0 6,14 * * *"
    for cron in ("0 6,14 * * *", "*/5 9-17 * * 1-5", "0 10 * * MON-FRI"):
        assert friendly_to_cron(cron_to_friendly(cron)) == cron


@pytest.mark.parametrize("cron", [None, "", "   ", "0 6 * *", "0 6 * * * *", "99 6 * * *",
                                  "every day", 7])
def test_a_custom_cron_that_is_not_five_valid_fields_is_refused(cron):
    """Five fields, each one croniter parses: a six-field (seconds) cron is valid to croniter
    but is no cron the rest of the console reads, so it is refused here rather than stored."""
    with pytest.raises(ValueError, match="cron"):
        friendly_to_cron({"frequency": "custom", "cron": cron})


def test_the_routine_patch_saves_a_custom_cron(api_client, make_routine):
    c, _ = api_client
    root = make_routine(slug="cust")
    body = {"schedule": {"friendly": {"frequency": "custom", "cron": "0 6,14 * * *"}}}
    assert c.patch("/api/routines/cust", json=body).status_code == 200
    sched = routine_yaml(root)["schedule"]
    assert sched["cron"] == "0 6,14 * * *"
    assert sched["tz"] == server_tz()
    bad = {"schedule": {"friendly": {"frequency": "custom", "cron": "0 25 * * *"}}}
    r = c.patch("/api/routines/cust", json=bad)
    assert r.status_code == 400 and "cron" in r.json()["detail"]
    assert routine_yaml(root)["schedule"]["cron"] == "0 6,14 * * *"


@pytest.mark.parametrize(("spec", "stray"), [
    # THE case: `daily` reads only `time`, so this asked for Mondays and got every day
    ({"frequency": "daily", "weekdays": [1]}, "'weekdays'"),
    ({"frequency": "hourly", "time": "06:30"}, "'time'"),
    ({"frequency": "daily", "minute": 30}, "'minute'"),
    ({"frequency": "monthly", "time": "06:30", "weekdays": [1]}, "'weekdays'"),
    ({"frequency": "weekly", "time": "06:30", "weekdays": [1], "day": 3}, "'day'"),
    ({"frequency": "custom", "cron": "0 6 * * *", "time": "06:00"}, "'time'"),
    ({"frequency": "manual", "time": "06:30"}, "'time'"),
    # a misspelled frequency falls through to the `manual` default, which reads NOTHING:
    # the misspelling is the stray key, so the spec is refused instead of becoming manual
    ({"freqency": "daily", "time": "06:30"}, "'freqency'"),
    ({"frequency": "weekly", "time": "08:00", "weekday": 1}, "'weekday'"),
    ({"frequency": "daily", "hour": 18}, "'hour'"),
])
def test_a_key_of_another_cadence_is_refused_not_ignored(spec, stray):
    """F973. Every cadence but `weekly` reads its keys with `spec.get`, so a key belonging to
    a DIFFERENT cadence was accepted and IGNORED: the save answered `updated: ["schedule"]`
    for a schedule nobody asked for — "asked weekly, got daily", firing 7x as often with
    nothing saying the day list was dropped. The refusal names the stray key and the keys the
    cadence does take, because that is where the spelling is learned.
    """
    problem = schedule.spec_problem(spec)
    assert stray in problem and "weekdays" in problem, problem
    with pytest.raises(ValueError, match="not a"):
        friendly_to_cron(spec)


def test_the_vocabulary_is_derived_from_the_translator_not_copied():
    """`SPEC_KEYS` must stay the keys `friendly_to_cron` really reads — a second list would
    drift, and the drift is invisible: the translator silently ignores what it does not read.
    So probe the translator itself. Every legal key must be CONSUMED (dropping it changes the
    cron, or is refused outright), and no key of another cadence may be.
    """
    valid = {"hourly": {"frequency": "hourly", "minute": 15},
             "daily": {"frequency": "daily", "time": "07:30"},
             "weekly": {"frequency": "weekly", "time": "08:00", "weekdays": [1]},
             "monthly": {"frequency": "monthly", "time": "06:05", "day": 3},
             "custom": {"frequency": "custom", "cron": "0 6,14 * * *"}}
    assert set(valid) | {"manual", "disabled"} == set(schedule.SPEC_KEYS)
    for freq, spec in valid.items():
        assert set(spec) - {"frequency"} == schedule.SPEC_KEYS[freq]
        for key in schedule.SPEC_KEYS[freq]:
            lesser = {k: v for k, v in spec.items() if k != key}
            # a key the translator reads either changes the cron when dropped, or is required
            try:
                assert friendly_to_cron(lesser) != friendly_to_cron(spec), (freq, key)
            except ValueError:
                pass
    for freq in ("manual", "disabled"):
        assert friendly_to_cron({"frequency": freq}) == ""


def test_the_patch_route_refuses_a_stray_inner_key_as_a_422(api_client, make_routine):
    """F973: `extra="forbid"` guarded the OUTER schedule keys and nothing guarded the inner
    ones. A stray key inside `friendly` is now a 422 naming it, exactly as a stray key beside
    it is — and the stored schedule is untouched.
    """
    c, _ = api_client
    root = make_routine(slug="vocab")
    before = routine_yaml(root)["schedule"]["cron"]
    for body in ({"frequency": "daily", "weekdays": [1]},
                 {"freqency": "daily", "time": "06:30"},
                 {"frequency": "daily", "hour": 18},
                 {"frequency": "weekly", "time": "08:00", "weekday": 1}):
        r = c.patch("/api/routines/vocab", json={"schedule": {"friendly": body}})
        assert r.status_code == 422, (body, r.status_code, r.text)
        assert "weekdays" in r.text, r.text
        assert routine_yaml(root)["schedule"]["cron"] == before
    # a VALUE the vocabulary allows but the translator refuses keeps its one 400 voice
    bad = c.patch("/api/routines/vocab",
                  json={"schedule": {"friendly": {"frequency": "weekly", "time": "08:00",
                                                  "weekdays": [9]}}})
    assert bad.status_code == 400 and "invalid schedule" in bad.json()["detail"]
    # the regression half: a valid spec of each cadence still saves
    for spec, cron in (({"frequency": "hourly", "minute": 15}, "15 * * * *"),
                       ({"frequency": "daily", "time": "07:30"}, "30 7 * * *"),
                       ({"frequency": "weekly", "time": "08:00", "weekdays": [1]}, "0 8 * * 1"),
                       ({"frequency": "monthly", "time": "06:05", "day": 3}, "5 6 3 * *"),
                       ({"frequency": "manual"}, "")):
        ok = c.patch("/api/routines/vocab", json={"schedule": {"friendly": spec}})
        assert ok.status_code == 200, (spec, ok.text)
        assert routine_yaml(root)["schedule"]["cron"] == cron, spec


def test_dow_range_reads_as_weekly_set():
    """F347: a hand-written '1-5' dow (how cron-literate users say weekdays) reads back
    as the same weekly SET the editor produces — not as an opaque custom cron."""
    f = cron_to_friendly("0 10 * * 1-5")
    assert f == {"frequency": "weekly", "time": "10:00", "weekdays": [1, 2, 3, 4, 5]}
    assert cron_to_friendly("0 10 * * 5,1,3")["weekdays"] == [1, 3, 5]
    # names/steps stay custom — parsing half a vocabulary would lie about the schedule
    assert cron_to_friendly("0 10 * * MON-FRI")["frequency"] == "custom"
    assert cron_to_friendly("0 10 * * */2")["frequency"] == "custom"


def test_describe():
    assert describe("") == "Manual"
    assert describe("0 7 * * 1") == "Every Monday at 07:00"
    assert describe("30 6 * * *") == "Every day at 06:30"
    assert describe("0 8 3 * *") == "Every month on day 3 at 08:00"
    assert describe("0 10 * * 1-5") == "Every weekday at 10:00"
    assert describe("0 10 * * 1,3,5") == "Every Monday, Wednesday and Friday at 10:00"


def test_invalid_friendly():
    with pytest.raises(ValueError):
        friendly_to_cron({"frequency": "daily", "time": "25:00"})
    with pytest.raises(ValueError):
        friendly_to_cron({"frequency": "weekly", "time": "08:00", "weekdays": [9]})
    with pytest.raises(ValueError):   # an empty set would mean "never" — refuse it loudly
        friendly_to_cron({"frequency": "weekly", "time": "08:00", "weekdays": []})
    with pytest.raises(ValueError):   # the retired single-weekday shape must not slip through
        friendly_to_cron({"frequency": "weekly", "time": "08:00", "weekday": 1})


@pytest.mark.parametrize("spec", [
    {"frequency": "hourly", "minute": None},
    {"frequency": "monthly", "time": "07:00", "day": None},
    {"frequency": "weekly", "time": "07:00", "weekdays": [None]},
    {"frequency": "weekly", "time": "07:00", "weekdays": ["mon"]},
    "daily",
])
def test_every_malformed_spec_is_a_value_error(spec):
    """The routine PATCH answers 400 for the ValueError this promises and catches nothing
    else, so a null field (TypeError) or a spec that is no mapping (AttributeError) was a 500."""
    with pytest.raises(ValueError):
        friendly_to_cron(spec)


@pytest.fixture
def etc(monkeypatch, tmp_path):
    """The two /etc files server_tz reads, pointed at tmp — absent until a test writes them."""
    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.setattr("rsched.config.timezone.ETC_TIMEZONE", tmp_path / "timezone")
    monkeypatch.setattr("rsched.config.timezone.ETC_LOCALTIME", tmp_path / "localtime")
    return tmp_path


def test_server_tz_honors_tz_env(monkeypatch, etc):
    """A TZ env var (how a container is told its zone) wins outright — no filesystem
    probing needed."""
    (etc / "timezone").write_text("Europe/Berlin\n", encoding="utf-8")
    monkeypatch.setenv("TZ", ":Europe/Vienna")   # the leading colon form is valid
    assert server_tz() == "Europe/Vienna"


def test_server_tz_reads_etc_timezone_when_localtime_is_not_a_symlink(etc):
    """In a container, /etc/localtime is a bind-mounted FILE (the symlink trick dies) and
    /etc/timezone names the zone — server_tz falls through to it."""
    (etc / "localtime").write_bytes(b"TZif2-binary-blob")          # a file, not a symlink
    (etc / "timezone").write_text("Europe/Vienna\n", encoding="utf-8")
    assert server_tz() == "Europe/Vienna"


def test_server_tz_reads_the_localtime_symlinks_target(etc):
    """With no /etc/timezone, the symlink's TARGET names the zone (it need not exist here:
    the key is read off the path under `zoneinfo/`)."""
    (etc / "localtime").symlink_to(etc / "usr" / "share" / "zoneinfo" / "Europe" / "Vienna")
    assert server_tz() == "Europe/Vienna"


@pytest.mark.parametrize("tz", [":{localtime}", "CET-1CEST,M3.5.0,M10.5.0/3",
                                "Not/AZone", "Europe/"])
def test_a_tz_no_zoneinfo_loads_falls_through_to_the_next_source(monkeypatch, etc, tz):
    """The answer is WRITTEN beside every cron the console saves, so a TZ value ZoneInfo cannot
    load — the systemd idiom `:/etc/localtime` where that is a bind-mounted plain FILE (a
    container's), a POSIX rule, a typo — must not win. It used to be returned verbatim,
    poisoning every routine.yaml saved after it."""
    (etc / "localtime").write_bytes(b"TZif2-binary-blob")
    (etc / "timezone").write_text("Europe/Vienna\n", encoding="utf-8")
    monkeypatch.setenv("TZ", tz.format(localtime=etc / "localtime"))
    assert server_tz() == "Europe/Vienna"


def test_a_tz_naming_a_zoneinfo_path_reads_as_its_key(monkeypatch, etc):
    monkeypatch.setenv("TZ", ":/usr/share/zoneinfo/America/New_York")
    assert server_tz() == "America/New_York"


def test_server_tz_degrades_to_utc_when_zone_is_undetectable(etc):
    """server_tz never raises: no source naming a loadable zone falls back to 'UTC' (the
    scheduler still needs SOME zone to compute fires)."""
    assert server_tz() == "UTC"
    (etc / "timezone").write_text("Mars/Olympus_Mons\n", encoding="utf-8")
    (etc / "localtime").symlink_to(etc / "localtime")                # a symlink loop
    assert server_tz() == "UTC"
