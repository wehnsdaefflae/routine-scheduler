"""`rsched postdeploy`: one line per check of a fixed list, a session record appended to the
instance, and exit 1 as soon as one check fails, the instance not answering included.
"""

import json
import os
from datetime import timedelta

import pytest

from rsched.cli import main
from rsched.daemon import postdeploy_probe
from rsched.daemon.postdeploy import CHECK_NAMES, FAIL, PASS, RECORD_FILE
from rsched.sandbox import owncode

BUILD = "ca142b06 2026-10-23"


def _postdeploy(*words: str) -> int:
    return main(["postdeploy", *words])


def _backup(monkeypatch, state: str = "ok", said: str = "fresh") -> dict:
    """Stand in for the backup watch: what it was asked."""
    asked: dict = {}
    monkeypatch.setattr("rsched.readmodels.backup_state.staleness",
                        lambda **kw: asked.update(kw) or (state, said))
    return asked


@pytest.fixture
def healthy(monkeypatch, cli_server):
    """A live instance that answers with the build the checkout is at, and a fresh backup."""
    version = postdeploy_probe.checkout_version(cli_server.source_repo)
    monkeypatch.setattr(postdeploy_probe, "read_status",
                        lambda url, token: ({"version": version, "build": BUILD,
                                             "disk_build": BUILD, "build_skew": False,
                                             "server_tz": "Europe/Berlin", "active_runs": {}}, ""))
    # The zone database and the environment the suite runs from are not the subject here.
    monkeypatch.setattr(postdeploy_probe, "utc_offsets",
                        lambda: dict.fromkeys(postdeploy_probe.UTC_NAMES, (timedelta(),) * 2))
    monkeypatch.setattr(owncode, "exposed", lambda roots: [])
    monkeypatch.setattr(owncode, "shared_packages", list)
    _backup(monkeypatch)
    return cli_server


def _rows(server) -> list[dict]:
    text = (server.routines_home / RECORD_FILE).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_the_command_prints_one_line_per_check_and_exits_zero_when_clean(healthy, capsys):
    code = _postdeploy()

    out = capsys.readouterr().out
    assert code == 0
    for name in CHECK_NAMES:
        assert name in out, out
    assert out.count("\n") == len(CHECK_NAMES) + 1      # and the summary, nothing else
    assert "nothing to act on" in out


def test_the_zone_database_row_fails_where_utc_is_not_utc(healthy, monkeypatch, capsys):
    """A container whose zone file named UTC holds local time fires every routine that names UTC
    hours off, and nothing else on the list would say so."""
    shifted = dict.fromkeys(postdeploy_probe.UTC_NAMES, (timedelta(hours=1), timedelta(hours=2)))
    monkeypatch.setattr(postdeploy_probe, "utc_offsets", lambda: shifted)
    assert _postdeploy("--no-record") == 1
    assert f"{FAIL}  zone-database" in capsys.readouterr().out


def test_the_session_is_appended_to_the_instances_own_record(healthy):
    """The build is the whole stamp the instance served, never a prefix of it."""
    assert _postdeploy() == 0
    [row] = _rows(healthy)
    assert set(row) == {"ts", "url", "version", "build", "verdicts", "details", "summary", "exit"}
    assert set(row["verdicts"]) == set(CHECK_NAMES)
    assert row["exit"] == 0 and row["build"] == BUILD
    assert row["url"].startswith("http://127.0.0.1:")
    _postdeploy()
    assert _rows(healthy)[0] == row and len(_rows(healthy)) == 2


def test_no_record_prints_the_checklist_and_writes_nothing(healthy, capsys):
    assert _postdeploy("--no-record") == 0
    assert CHECK_NAMES[0] in capsys.readouterr().out
    assert not (healthy.routines_home / RECORD_FILE).exists()


def test_an_instance_that_never_answered_exits_one_and_still_records_the_session(
        monkeypatch, cli_server, capsys):
    monkeypatch.setattr(postdeploy_probe, "read_status", lambda url, token: (None, "unreachable"))
    _backup(monkeypatch)

    assert _postdeploy("--url", "http://192.0.2.10:8321") == 1

    out, err = capsys.readouterr()
    assert "http://192.0.2.10:8321" in out and "--url" in out
    assert "before you walk away" in err
    assert _rows(cli_server)[0]["exit"] == 1


def test_a_mistyped_url_is_a_finding_and_not_a_traceback(cli_server, monkeypatch, capsys):
    _backup(monkeypatch)
    assert _postdeploy("--url", "127.0.0.1:8321", "--no-record") == 1
    assert "no answer from 127.0.0.1:8321" in capsys.readouterr().out


def test_the_default_url_comes_from_the_configs_own_port_and_says_so(healthy, capsys):
    _postdeploy("--no-record")
    out = capsys.readouterr().out
    assert f"http://127.0.0.1:{healthy.port}" in out
    assert "config bind/port" in out


def test_an_unreadable_backup_record_turns_the_whole_command_red(healthy, monkeypatch, capsys,
                                                                 tmp_path):
    """The real backup watch over roots that hold no stamp: the absence of the record is the
    finding, and the rest of the checklist is still reported."""
    monkeypatch.undo()
    monkeypatch.setattr("rsched.cli.instance.load_server_config", lambda: (healthy, []))
    monkeypatch.setattr(postdeploy_probe, "read_status",
                        lambda url, token: ({"version": "0.444.0", "build": "", "disk_build": "",
                                             "build_skew": False, "server_tz": "UTC"}, ""))
    monkeypatch.setenv("RSCHED_MIRROR", str(tmp_path / "not-mounted"))
    monkeypatch.setenv("RSCHED_BACKUP_LOCAL", str(tmp_path / "nor-this"))
    monkeypatch.setenv("RSCHED_BACKUP_SETTINGS_FILE", os.devnull)

    assert _postdeploy("--no-record") == 1

    out = capsys.readouterr().out
    assert f"{FAIL}  backup-freshness" in out and "ABSENCE" in out
    assert f"{PASS}  served-identity" in out


def test_the_backup_watch_is_asked_about_the_servers_own_home(healthy, monkeypatch):
    """The attempts record lies under the configured routines home."""
    asked = _backup(monkeypatch)
    _postdeploy("--no-record")
    assert asked == {"routines_home": healthy.routines_home}
