"""`rsched drain` as tools outside the package call it: its options, exit codes and `--json` keys
are a contract, and who lifts a pause is decided by who holds it."""

from __future__ import annotations

import argparse
import json
import time
from types import SimpleNamespace

import pytest

from rsched.cli import live_runs, main
from rsched.scheduling import pause
from run_builders import mk_run

#: What a deployed tool relies on. Adding is free; removing or changing a line breaks that tool.
OPTIONS = {"--timeout": 1800, "--poll": 15, "--holder": "drain", "--json": False,
           "--resume": False, "--status": False}
DRAIN_KEYS = {"drained": bool, "working": list, "parked": list, "paused_by": list,
              "was_paused": bool}
PAUSE_KEYS = {"paused": bool, "paused_by": list}


@pytest.fixture
def drain(cli_server, capsys):
    """Run `rsched drain …` through the real parser: (exit code, the JSON object, stderr)."""
    def _run(*words: str) -> tuple[int, dict, str]:
        capsys.readouterr()
        code = main(["drain", "--json", "--poll", "0", *words])
        out, err = capsys.readouterr()
        assert out.count("\n") == 1, out               # one object, one line, nothing else
        return code, json.loads(out), err
    return _run


@pytest.fixture
def busy(make_routine):
    return mk_run(make_routine(slug="busy"), "20260701-070000", "running", pid=999999)


def _during_the_wait(monkeypatch, act) -> None:
    """`act` runs where the drain sleeps between two checks; no other thread's sleep is touched."""
    monkeypatch.setattr(live_runs, "time", SimpleNamespace(monotonic=time.monotonic,
                                                           sleep=lambda _s: act()))


def _options() -> dict[str, object]:
    sub = argparse.ArgumentParser().add_subparsers()
    live_runs.add_parser(sub)
    return {option: action.default for action in sub.choices["drain"]._actions
            for option in action.option_strings if option not in ("-h", "--help")}


def test_the_options_are_the_promised_ones():
    assert _options().items() >= OPTIONS.items()


def test_the_json_keys_are_the_promised_ones(drain):
    for words, keys in (((), DRAIN_KEYS), (("--status",), PAUSE_KEYS), (("--resume",), PAUSE_KEYS)):
        answer = drain(*words)[1]
        assert {k: type(answer.get(k)) for k in keys} == keys


def test_the_exit_codes_are_the_promised_ones(drain, busy, make_routine):
    code, answer, err = drain("--timeout", "0")
    assert (code, answer["drained"], answer["working"]) == (1, False, ["busy:20260701-070000"])
    assert "busy:20260701-070000" in err
    mk_run(make_routine(slug="other"), "20260701-080000", "waiting_user", pid=999999)
    (busy / "status.json").unlink()
    code, answer, err = drain("--timeout", "0")
    assert (code, answer["drained"], answer["working"]) == (0, True, [])
    assert answer["parked"] == ["other:20260701-080000"] and "other:20260701-080000" in err
    for wrong in (["--nope"], ["--holder", "operator"], ["--holder", "a b"],
                  ["--resume", "--status"]):
        with pytest.raises(SystemExit) as usage:
            drain(*wrong)
        assert usage.value.code == 2


def test_the_help_states_the_exit_codes_and_the_json(capsys):
    with pytest.raises(SystemExit):
        main(["drain", "--help"])
    text = capsys.readouterr().out
    assert "exit codes:" in text
    assert all(key in text for key in (*DRAIN_KEYS, *PAUSE_KEYS))


def test_a_drain_lifts_the_pause_it_set(drain, cli_server):
    assert drain()[1] == {"drained": True, "working": [], "parked": [], "paused_by": ["drain"],
                          "was_paused": False}
    assert drain("--resume")[:2] == (0, {"paused": False, "paused_by": []})
    assert not pause.paused(cli_server)


def test_a_drain_leaves_the_operators_pause(drain, cli_server):
    pause.set_paused(cli_server, True)
    cycle = pause.generation(cli_server)
    answer = drain()[1]
    assert answer["was_paused"] and answer["paused_by"] == ["operator"]
    code, answer, err = drain("--resume")
    assert (code, answer) == (0, {"paused": True, "paused_by": ["operator"]})
    assert "paused by the operator and stays paused" in err
    assert pause.generation(cli_server) == cycle


@pytest.mark.parametrize("paused_again", [False, True])
def test_a_drain_whose_pause_the_operator_lifts_fails(drain, cli_server, busy, monkeypatch,
                                                      paused_again):
    """Also when he pauses anew: runs may have started between the two pauses."""
    def lift():
        (busy / "status.json").unlink(missing_ok=True)      # quiet now, and still not drained
        pause.set_paused(cli_server, False)
        if paused_again:
            pause.set_paused(cli_server, True)
    _during_the_wait(monkeypatch, lift)
    code, answer, err = drain("--timeout", "60")
    assert (code, answer["drained"], answer["working"]) == (1, False, [])
    assert "scheduling was resumed while this drain waited" in err
    assert pause.paused(cli_server) is paused_again


def test_a_lifted_pause_ends_the_wait_before_its_time(drain, cli_server, busy, monkeypatch):
    _during_the_wait(monkeypatch, lambda: pause.set_paused(cli_server, False))
    code, answer, _err = drain("--timeout", "3600")
    assert (code, answer["working"]) == (1, ["busy:20260701-070000"])


def test_the_pause_stays_until_the_last_of_two_drains_resumes(drain, cli_server):
    drain()
    answer = drain("--holder", "gateway")[1]
    assert answer["was_paused"] and answer["paused_by"] == ["drain", "gateway"]
    code, answer, err = drain("--resume")
    assert (code, answer["paused_by"]) == (0, ["gateway"])
    assert "rsched drain --resume --holder gateway" in err
    code, answer, err = drain("--resume")                          # it holds nothing any more
    assert (code, answer["paused"]) == (0, True) and "nothing to lift" in err
    assert drain("--resume", "--holder", "gateway")[1] == {"paused": False, "paused_by": []}


def test_a_drain_that_died_can_still_be_seen_and_lifted(drain, cli_server, busy, monkeypatch):
    class _KilledError(Exception):
        """The process ends here: nothing after the wait runs."""

    def killed():
        raise _KilledError
    _during_the_wait(monkeypatch, killed)
    with pytest.raises(_KilledError):
        drain("--holder", "gateway")
    code, answer, err = drain("--status")
    assert (code, answer) == (0, {"paused": True, "paused_by": ["gateway"]})
    assert "held by gateway" in err
    assert drain("--holder", "gateway", "--timeout", "0")[1]["was_paused"]   # joined, not doubled
    assert not drain("--resume", "--holder", "gateway")[1]["paused"]


def test_nothing_to_resume_is_no_failure(drain):
    code, answer, err = drain("--resume")
    assert (code, answer["paused"]) == (0, False)
    assert "nothing to lift" in err and "not paused" in err
