"""The checklist run after a deploy: what each check says of what it was shown, that anything it
could not establish is a note and never a pass, and that only a FAIL moves the exit code.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from rsched.daemon import postdeploy_probe
from rsched.daemon.postdeploy import (
    CHECK_NAMES,
    FAIL,
    NO_ANSWER,
    NOTE,
    PASS,
    Check,
    PathStat,
    backup_freshness,
    build_skew,
    exit_code,
    model_chain_depth,
    record_row,
    served_identity,
    state_path_ownership,
    summary_line,
)
from rsched.readmodels import backup_state

NOW = datetime(2026, 10, 23, 3, 0, tzinfo=UTC)


def _status(**over) -> dict:
    """An `/api/status` payload as `web/system/status.py` builds it, overridable per test."""
    return {"version": "0.444.0", "build": "ca142b06 2026-10-23", "disk_build": "ca142b06 2026-10-23",
            "build_skew": False, "server_tz": "Europe/Berlin", "active_runs": {}, **over}


# ---- what is served, against what was built -------------------------------------------------


def test_a_daemon_serving_an_older_version_than_the_checkout_is_the_deploy_that_never_landed():
    """The commonest silent failure: `docker compose up -d` compares the config, finds no drift
    because the source is bind-mounted, and starts nothing."""
    check = build_skew(_status(version="0.443.0"), "0.444.0", "/home/operator/git-repos/rsched")

    assert check.verdict == FAIL
    assert "0.443.0" in check.detail and "0.444.0" in check.detail   # both numbers, not a verdict
    assert "never reloads" in check.detail                           # and what to do about it


def test_the_daemons_own_skew_verdict_is_read_and_not_recomputed():
    """The server alone holds both the stamp it booted with and the checkout's stamp now."""
    check = build_skew(_status(build_skew=True, disk_build="deadbeef 2026-10-23"), "0.444.0")

    assert check.verdict == FAIL
    assert "ca142b06 2026-10-23" in check.detail and "deadbeef 2026-10-23" in check.detail


def test_a_version_match_with_both_stamps_known_is_the_only_pass():
    check = build_skew(_status(), "0.444.0", "/repo")

    assert check.verdict == PASS
    assert "the deploy landed" in check.detail


def test_a_deployment_with_no_git_stamp_is_a_note_and_says_what_it_cannot_see():
    """Without a stamp the server never reports a skew, so the check must say what it cannot cover."""
    check = build_skew(_status(build="", disk_build=""), "0.444.0")

    assert check.verdict == NOTE
    assert "moved SINCE the boot cannot be seen" in check.detail


def test_an_unreadable_checkout_version_still_reports_the_served_one():
    check = build_skew(_status(), "", "/repo")

    assert check.verdict == NOTE
    assert "0.444.0" in check.detail and "__version__" in check.detail


def test_an_instance_that_did_not_answer_is_not_a_skew_finding_too():
    """One defect, one finding: the identity check already says that nothing answered."""
    check = build_skew(None, "0.444.0")

    assert check.verdict == NOTE
    assert "served-identity" in check.detail


# ---- the backup ---------------------------------------------------------------------------


def test_a_backup_record_that_cannot_be_read_at_all_fails_and_never_passes():
    """An absent record is how a backup that never runs looks, so it must not read as healthy."""
    check = backup_freshness("unknown", "no readable .rsched-backup-completed under any root")

    assert check.verdict == FAIL
    assert "ABSENCE" in check.detail
    assert "journalctl --user -u rsched-backup" in check.detail      # the next command to type


def test_a_stale_backup_says_the_instance_is_unprotected_now():
    check = backup_freshness("stale", "the last COMPLETE state snapshot finished 2026-10-04")

    assert check.verdict == FAIL
    assert "UNPROTECTED right now" in check.detail
    assert "whichever night it broke" in check.detail


def test_a_fresh_backup_passes_with_the_watchs_own_words():
    check = backup_freshness("ok", "last complete snapshot 2026-10-23T01:12:00+00:00")

    assert check.verdict == PASS
    assert check.detail == "last complete snapshot 2026-10-23T01:12:00+00:00"


def test_an_unrecognised_state_from_the_watch_is_a_note_and_not_a_false_pass():
    check = backup_freshness("something-new", "?")

    assert check.verdict == NOTE


@pytest.mark.parametrize(("age_days", "verdict"), [(1, PASS), (19, FAIL)])
def test_the_real_backup_watch_verdict_drives_the_check(tmp_path, age_days, verdict):
    """Driven through `backup_state.staleness`, the one reader of the backup's stamp."""
    root = tmp_path / "share"
    root.mkdir()
    when = NOW - timedelta(days=age_days)
    (root / backup_state.COMPLETED_STAMP).write_text(f"{when.isoformat()}\n", encoding="utf-8")

    state, detail = backup_state.staleness(now=NOW, roots=[root])

    assert backup_freshness(state, detail).verdict == verdict


def test_a_host_with_no_backup_root_mounted_reaches_the_absence_finding(tmp_path):
    state, detail = backup_state.staleness(now=NOW, roots=[tmp_path / "not-mounted"])

    assert state == "unknown"
    assert backup_freshness(state, detail).verdict == FAIL


# ---- who owns the state --------------------------------------------------------------------


def test_a_root_owned_file_inside_a_correctly_owned_home_is_named_with_its_uid():
    """The backup reads every home as the host user, so one unreadable file costs the snapshot of
    the whole home, every night."""
    stats = [PathStat("/home/operator/routines", exists=True, uid=1000),
             PathStat("/home/operator/.config/routine-scheduler/cliproxy/auth.json",
                      exists=True, uid=0)]

    check = state_path_ownership(stats, 1000)

    assert check.verdict == FAIL
    assert "cliproxy/auth.json is owned by uid 0" in check.detail   # the path AND the uid
    assert "chown" in check.detail


def test_a_home_that_does_not_exist_yet_is_a_note_and_not_a_failure():
    """State that appears only once a feature is used is a fresh install, not a broken one."""
    check = state_path_ownership([PathStat("/home/operator/routines", exists=True, uid=1000),
                                 PathStat("/home/operator/background", exists=False)], 1000)

    assert check.verdict == NOTE
    assert "/home/operator/background" in check.detail


def test_a_clean_but_bounded_walk_reports_that_it_was_bounded():
    """Stopped at its file cap, a walk that said PASS would vouch for what it never looked at."""
    clean = [PathStat("/home/operator/routines", exists=True, uid=1000)]

    assert state_path_ownership(clean, 1000).verdict == PASS
    bounded = state_path_ownership(clean, 1000, truncated=True)
    assert bounded.verdict == NOTE
    assert "file cap" in bounded.detail


def test_ownership_is_not_checked_when_the_reference_uid_is_unknown():
    check = state_path_ownership([], -1)

    assert check.verdict == NOTE
    assert "could not be determined" in check.detail


# ---- which instance answered ---------------------------------------------------------------


def test_the_instance_that_answered_is_printed_with_the_provenance_of_its_address():
    """Which box answered, and where its address came from, before any verdict: a deploy driven at
    the wrong host otherwise looks like a good one."""
    status = _status(active_runs={"routines/a": "a:1", "routines/b": "b:1"})
    check = served_identity("http://127.0.0.1:8321", status, "config bind/port")

    assert check.verdict == PASS
    assert "http://127.0.0.1:8321" in check.detail and "config bind/port" in check.detail
    assert "0.444.0" in check.detail and "ca142b06" in check.detail
    assert "2 run(s) active" in check.detail


def test_nothing_answering_fails_and_disclaims_every_verdict_below_it():
    check = served_identity("http://192.0.2.10:8321", None, "--url")

    assert check.verdict == FAIL
    assert "nothing below is a verdict" in check.detail


def test_each_kind_of_silence_is_worded_as_its_own_next_move():
    """A busy daemon is waited for; a port nobody listens on is the wrong host or a dead one."""
    busy = served_identity("http://127.0.0.1:8321", None, "config bind/port", "timeout", 7)
    down = served_identity("http://127.0.0.1:8321", None, "config bind/port", "refused", 7)

    assert busy.verdict == down.verdict == FAIL
    assert "in 7 attempts" in busy.detail and "up but busy" in busy.detail
    assert "right host" not in busy.detail
    assert "nothing is listening" in down.detail and "right host" in down.detail
    for detail in (busy.detail, down.detail):
        assert detail.startswith("no answer from http://127.0.0.1:8321 (config bind/port)")
        assert "nothing below is a verdict" in detail
    assert set(NO_ANSWER) >= set(postdeploy_probe.RETRYABLE)


def test_a_payload_that_is_not_an_rsched_status_says_so_rather_than_passing():
    check = served_identity("http://127.0.0.1:8321", {"ok": True}, "--url")

    assert check.verdict == NOTE
    assert "different service" in check.detail


# ---- whether the fleet's model roles can fail over -----------------------------------------


def test_a_fleet_that_can_fail_over_passes_and_says_how_many_routines_it_read():
    check = model_chain_depth([], 26, True)
    assert (check.name, check.verdict) == ("model-chain-depth", PASS)
    assert "26 routine(s)" in check.detail


def test_roles_that_cannot_fail_over_are_a_note_naming_them():
    """Each problem comes through as worded, evidence included, or nobody could act on it. A note,
    because whether this instance's providers leave anywhere else to go is the operator's
    judgement."""
    problems = [f"routine-{i}: models.main 'Sonnet' has no reachable fallback" for i in range(5)]

    check = model_chain_depth(problems, 26, True)

    assert check.verdict == NOTE
    assert "5 role(s) across 26 routine(s)" in check.detail
    assert "routine-0: models.main 'Sonnet' has no reachable fallback" in check.detail
    assert "(+2 more)" in check.detail, "three shown, the rest counted — not one line per role"


def test_an_unreadable_catalog_is_reported_as_such_and_never_as_a_clean_bill():
    """A role whose model is not in the catalog is skipped, so a catalog that failed to load gives
    zero problems, which looks exactly like a healthy fleet."""
    check = model_chain_depth([], 0, False)

    assert check.verdict == NOTE
    assert check.verdict != PASS
    assert "could not be read" in check.detail
    assert "reads exactly like a healthy fleet" in check.detail


# ---- the session's output ------------------------------------------------------------------


def test_only_a_fail_moves_the_exit_code():
    """The exit code means one thing: act before walking away."""
    notes = [Check("a", PASS, ""), Check("b", NOTE, ""), Check("c", PASS, "")]

    assert exit_code(notes) == 0
    assert exit_code([*notes, Check("d", FAIL, "")]) == 1
    assert exit_code([]) == 0


def test_the_summary_names_what_to_act_on_and_not_only_a_count():
    checks = [Check("served-identity", PASS, ""), Check("build-skew", FAIL, ""),
              Check("backup-freshness", FAIL, ""), Check("state-path-ownership", NOTE, "")]

    line = summary_line(checks)

    assert "ACT: build-skew, backup-freshness" in line
    assert "2 FAIL" in line and "1 PASS" in line


def test_a_clean_session_says_there_is_nothing_to_act_on():
    assert "nothing to act on" in summary_line([Check("served-identity", PASS, "")])


def test_a_whole_session_renders_exactly_this_block():
    """Byte for byte, because this output is the product: the verdict leads, so a column scans."""
    checks = [served_identity("http://127.0.0.1:8321", _status(), "config bind/port"),
              build_skew(_status(version="0.443.0"), "0.444.0", "/home/operator/git-repos/rsched"),
              backup_freshness("ok", "last complete snapshot 2026-10-23T01:12:00+00:00"),
              state_path_ownership([PathStat("/home/operator/routines", exists=True, uid=1000)], 1000)]

    block = "\n".join([*(c.line() for c in checks), summary_line(checks)])

    assert block == (
        "PASS  served-identity       http://127.0.0.1:8321 (config bind/port) — rsched 0.444.0, "
        "build ca142b06 2026-10-23, tz Europe/Berlin, 0 run(s) active\n"
        "FAIL  build-skew            the daemon serves 0.443.0 and the checkout at "
        "/home/operator/git-repos/rsched is 0.444.0 — the deploy did NOT relaunch the process (or it "
        "relaunched from another tree). `docker compose up -d` never reloads bind-mounted code\n"
        "PASS  backup-freshness      last complete snapshot 2026-10-23T01:12:00+00:00\n"
        "PASS  state-path-ownership  all 1 state path(s) are owned by uid 1000, the uid the "
        "daemon writes as\n"
        "4 checks: 3 PASS · 1 FAIL — ACT: build-skew")
    assert exit_code(checks) == 1


def test_the_record_row_keeps_every_verdict_by_name():
    """Keyed by check NAME, so a row stays readable when the checklist grows."""
    checks = [Check("served-identity", PASS, "answered"), Check("build-skew", FAIL, "skewed")]

    row = record_row("2026-10-23T03:00:00+00:00", "http://127.0.0.1:8321", _status(), checks)

    assert row["ts"] == "2026-10-23T03:00:00+00:00"
    assert row["version"] == "0.444.0" and row["build"] == "ca142b06 2026-10-23"
    assert row["verdicts"] == {"served-identity": PASS, "build-skew": FAIL}
    assert row["details"]["build-skew"] == "skewed"
    assert row["exit"] == 1
    assert "ACT: build-skew" in row["summary"]


def test_a_row_for_an_instance_that_never_answered_still_records_the_session():
    row = record_row("2026-10-23T03:00:00+00:00", "http://nope:8321", None,
                     [Check("served-identity", FAIL, "no answer")])

    assert row["version"] == "" and row["build"] == ""
    assert row["exit"] == 1


def test_the_deploy_guide_documents_every_check_in_order():
    """The command and deploy/DOCKER.md's table must agree about what was looked at."""
    guide = (Path(__file__).resolve().parents[2] / "deploy" / "DOCKER.md").read_text(encoding="utf-8")
    rows = [line.split("`")[1] for line in guide.splitlines() if line.startswith("| `")]

    assert [name for name in rows if name in CHECK_NAMES] == list(CHECK_NAMES)
