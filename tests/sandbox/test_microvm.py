"""A selected util call's micro-VM (D170): what the guest is given, how a call that cannot boot
falls back or is refused, and the file protocol the guest and the launcher speak."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

from rsched.execution.process import Jailed
from rsched.redaction.captured_output import CapturedOutput
from rsched.sandbox import landlock, sandboxprofile
from rsched.sandbox.microvm import guest, launch, microvm
from rsched.sandbox.sandbox import SandboxRefusal


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    for rel in (".claude", ".config/gh", ".cache", ".local/bin", "own/state"):
        (h / rel).mkdir(parents=True)
    (h / ".gitconfig").write_text("[user]\n")
    monkeypatch.setenv("HOME", str(h))
    return h


def _jailed(spec: dict, *cmd: str) -> list[str]:
    return [sys.executable, str(Path(landlock.__file__).resolve()), json.dumps(spec), "--", *cmd]


def test_the_guest_is_given_the_jail_roots_minus_credentials_and_host_state(home, tmp_path):
    lib = tmp_path / "lib"
    (lib / "utils").mkdir(parents=True)
    link = tmp_path / "bin"
    link.symlink_to(lib)
    spec = {"ro": ["/proc", str(lib), str(lib / "utils"), str(home / ".gitconfig"),
                   str(home / ".config/gh"), str(link)],
            "rw": [microvm.GUEST_MADE[4], str(home / ".claude"), str(home / ".cache"), str(home / "own/state")],
            "ls": [str(home / "own")]}
    table, shares = microvm.compose(spec, home / "own")
    rows = {path: how for _, path, how in table}
    assert rows[str(lib)] == "ro" and str(lib / "utils") not in rows   # folded into its parent
    assert rows[str(home / ".cache")] == "ov"                          # writes stay in the guest
    assert rows[str(home / "own")] == "rw" and str(home / "own/state") not in rows
    assert rows[str(home / ".gitconfig")] == "file" and rows[str(link)] == "link"
    assert not {*microvm.GUEST_MADE, str(home / ".claude"), str(home / ".config/gh")} & set(rows)
    assert shares == 3


def test_a_call_past_the_share_ceiling_or_with_a_file_write_root_gets_no_guest(home, tmp_path,
                                                                              monkeypatch):
    monkeypatch.setattr(sandboxprofile, "SHARE_CEILING", 2)
    roots = [tmp_path / f"r{i}" for i in range(3)]
    for r in roots:
        r.mkdir()
    assert "shares" in microvm.compose({"ro": [str(r) for r in roots]}, None)
    (tmp_path / "f.txt").write_text("x")
    assert "is a file" in microvm.compose({"rw": [str(tmp_path / "f.txt")]}, None)


def test_prepare_writes_a_private_control_dir_and_runs_the_jail_inside(home, tmp_path):
    spec = {"ro": [str(tmp_path / "home" / ".local/bin")], "rw": [], "net": True}
    prepared = microvm.prepare(_jailed(spec, "uv", "run"), env={"K": "v"}, cwd=home / "own",
                               own_dir=home / "own")
    assert not isinstance(prepared, str)
    ctl = prepared.ctl
    assert stat.S_IMODE((ctl / "call.json").stat().st_mode) == 0o600
    call = json.loads((ctl / "call.json").read_text())
    assert call["cmd"][1:3] == ["/.vm/ctl/landlock.py", json.dumps(spec)]
    assert call["cmd"][-2:] == ["uv", "run"] and call["env"] == {"K": "v"}
    spec_out = json.loads((ctl / "launch.json").read_text())
    assert spec_out["net"] is True
    assert spec_out["shares"][0] == {"tag": "ctl", "dir": str(ctl), "real": str(ctl.resolve()),
                                      "ro": False}
    assert (ctl / "guest.py").is_file() and (ctl / "landlock.py").is_file()
    assert prepared.cmd[-1] == str(ctl)
    assert "not engaged" in microvm.prepare(["uv", "run"], env={}, cwd=home, own_dir=None)
    assert "working directory" in microvm.prepare(_jailed(spec, "x"), env={}, cwd=tmp_path,
                                                  own_dir=None)


def _ok(code: int = 0, err: str = "") -> Jailed:
    return Jailed(code, CapturedOutput("out"), CapturedOutput(err), False)


def test_an_unselected_call_and_the_off_setting_run_the_jail_untouched(home):
    calls = []
    for profile, mode in ((None, "strict"), (sandboxprofile.UNTRUSTED_INPUT, "off")):
        res = microvm.run(["c"], lambda c: calls.append(c) or _ok(), mode=mode, profile=profile,
                          own_dir=None, env={}, cwd=home)
        assert res.stderr == ""
    assert calls == [["c"], ["c"]]


def test_a_host_without_a_guest_falls_back_out_loud_or_refuses_under_strict(home, monkeypatch):
    monkeypatch.setattr(sandboxprofile, "vm_available", lambda: "no kvm here")
    res = microvm.run(["c"], lambda c: _ok(), mode="permissive",
                      profile=sandboxprofile.UNTRUSTED_INPUT, own_dir=None, env={}, cwd=home)
    assert "no kvm here" in res.stderr and "Landlock jail instead" in res.stderr
    with pytest.raises(SandboxRefusal, match="no kvm here"):
        microvm.run(["c"], lambda c: _ok(), mode="strict",
                    profile=sandboxprofile.UNTRUSTED_INPUT, own_dir=None, env={}, cwd=home)


def test_a_guest_that_never_started_the_call_falls_back_and_one_that_did_never_reruns(
        home, monkeypatch):
    monkeypatch.setattr(sandboxprofile, "vm_available", lambda: "")
    spec = {"ro": [str(home / ".local/bin")], "rw": []}
    seen: list[list[str]] = []

    def go(cmd, *, started=False):
        seen.append(cmd)
        if not cmd[1].endswith("launch.py"):
            return _ok(0)
        if started:
            (Path(cmd[-1]) / "started").write_text("1")
        return _ok(launch.LAUNCH_FAILED, "micro-VM: the guest never started the call")

    res = microvm.run(_jailed(spec, "uv"), go, mode="permissive",
                      profile=sandboxprofile.UNTRUSTED_INPUT, own_dir=home / "own", env={},
                      cwd=home / "own")
    assert len(seen) == 2 and res.exit_code == 0 and "did not start" in res.stderr
    assert not Path(seen[0][-1]).exists()          # the control dir is gone either way
    seen.clear()
    res = microvm.run(_jailed(spec, "uv"), lambda c: go(c, started=True), mode="permissive",
                      profile=sandboxprofile.UNTRUSTED_INPUT, own_dir=home / "own", env={},
                      cwd=home / "own")
    assert len(seen) == 1 and res.exit_code == launch.LAUNCH_FAILED


def _started(out: Jailed):
    """A `go` whose launcher marks the guest as having STARTED the call, then returns `out`."""
    def go(cmd):
        if not cmd[1].endswith("launch.py"):
            raise AssertionError("a started guest's call is never run a second time")
        (Path(cmd[-1]) / "started").write_text("1")
        return out
    return go


def test_a_guest_that_fails_inside_names_the_credential_stores_it_withheld(home, monkeypatch):
    monkeypatch.setattr(sandboxprofile, "vm_available", lambda: "")
    spec = {"ro": [str(home / ".claude"), str(home / ".config/gh"), str(home / ".local/bin")],
            "rw": []}
    res = microvm.run(_jailed(spec, "git", "push"), _started(_ok(128, "fatal: could not read "
                                                                "Username for 'https://x'\n")),
                      mode="permissive", profile=sandboxprofile.UNTRUSTED_INPUT,
                      own_dir=home / "own", env={}, cwd=home / "own")
    first, rest = res.stderr.split("\n", 1)
    assert first.startswith("[isolation] this call ran in a micro-VM guest")
    assert ".claude" in first and ".config/gh" in first   # the stores THIS call's jail listed
    assert ".claude.json" not in first                    # and not the ones it never asked for
    assert "could not read Username" in rest              # the tool's own complaint survives


def test_a_failing_guest_that_withheld_nothing_says_so_rather_than_naming_a_store(home,
                                                                                  monkeypatch):
    monkeypatch.setattr(sandboxprofile, "vm_available", lambda: "")
    spec = {"ro": [str(home / ".local/bin")], "rw": []}
    res = microvm.run(_jailed(spec, "x"), _started(_ok(2, "boom\n")), mode="permissive",
                      profile=sandboxprofile.UNTRUSTED_INPUT, own_dir=home / "own", env={},
                      cwd=home / "own")
    assert "ran in a micro-VM guest" in res.stderr
    assert "no credential store was withheld" in res.stderr and ".claude" not in res.stderr


def test_a_guest_call_that_succeeded_or_ran_out_of_time_gets_no_isolation_line(home, monkeypatch):
    monkeypatch.setattr(sandboxprofile, "vm_available", lambda: "")
    spec = {"ro": [str(home / ".claude"), str(home / ".local/bin")], "rw": []}
    timed_out = Jailed(1, CapturedOutput("out"), CapturedOutput("slow"), True)
    for out in (_ok(0), timed_out):
        res = microvm.run(_jailed(spec, "git"), _started(out), mode="permissive",
                          profile=sandboxprofile.UNTRUSTED_INPUT, own_dir=home / "own", env={},
                          cwd=home / "own")
        assert "[isolation]" not in res.stderr


def test_the_guest_runner_writes_started_rc_and_done_around_the_call(tmp_path):
    (tmp_path / "call.json").write_text(json.dumps({
        "cmd": [sys.executable, "-c", "import sys; print('hi'); sys.exit(3)"],
        "env": {}, "cwd": str(tmp_path), "uid": 0, "gid": 0}))
    assert guest.main(tmp_path) == 0
    assert (tmp_path / "stdout").read_text() == "hi\n"
    assert (tmp_path / "rc").read_text() == "3"
    assert (tmp_path / "started").is_file() and (tmp_path / "done").is_file()


def test_the_launcher_relays_the_guests_result_and_names_how_it_ended(tmp_path, capfd):
    (tmp_path / "stdout").write_text("payload")
    (tmp_path / "serial.log").write_text("kernel says why")
    assert launch._relay(tmp_path, "hypervisor exit 1") == launch.LAUNCH_FAILED
    assert "kernel says why" in capfd.readouterr().err
    (tmp_path / "started").write_text("1")
    assert launch._relay(tmp_path, "hypervisor exit 1") == 1
    assert "do not simply run it again" in capfd.readouterr().err
    (tmp_path / "rc").write_text("4")
    (tmp_path / "done").write_text("1")
    assert launch._relay(tmp_path, "") == 4
    assert capfd.readouterr().out == "payload"


def test_a_tap_is_held_by_one_launcher_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "_HELD", [])
    spec = {"taps": ["rsvm0", "rsvm1"], "tap_locks": str(tmp_path / "locks")}
    assert [launch._claim_tap(spec) for _ in range(3)] == ["rsvm0", "rsvm1", None]


def test_the_container_entrypoint_makes_the_work_root_the_launcher_uses():
    """A bind mount under ~/.local/share leaves that directory root-owned in the container, so
    the call-directory root cannot be made by the run user there: without the entrypoint making
    it, every selected call fell back to the jail."""
    entry = Path(__file__).resolve().parents[2] / "deploy" / "docker-entrypoint.sh"
    assert f'"/home/mark/{microvm.WORK_ROOT}"' in entry.read_text(encoding="utf-8")


@pytest.mark.parametrize("swapped", ["root", "parent"])
def test_a_root_replaced_after_composing_is_not_shared_with_the_guest(home, tmp_path, monkeypatch,
                                                                       swapped):
    """The daemon would follow the link on the host, where the guest's own jail cannot see it."""
    (root := tmp_path / "a" / "root").mkdir(parents=True)
    (tmp_path / "b" / "root").mkdir(parents=True)
    started = []
    monkeypatch.setattr(launch, "_spawn", lambda cmd, _log, fd: started.append(
        str(Path(f"/proc/self/fd/{fd}").readlink())))
    monkeypatch.setattr(launch, "_socket_ready", lambda *_a: True)
    prepared = microvm.prepare(_jailed({"ro": [], "rw": [str(root)]}, "x"), env={}, cwd=root,
                               own_dir=None)
    assert not isinstance(prepared, str)
    spec = json.loads((prepared.ctl / "launch.json").read_text())
    assert launch._daemons(prepared.ctl, spec, None)[2] == "" and str(root) in started
    at = root if swapped == "root" else root.parent
    at.rename(tmp_path / "gone")
    at.symlink_to(tmp_path / "b" / "root" if swapped == "root" else tmp_path / "b")
    started.clear()
    why = launch._daemons(prepared.ctl, spec, None)[2]
    assert why == f"{root} was replaced after the call was composed"
    assert started == [str(prepared.ctl.resolve())]


def test_a_jail_refusal_after_the_guest_fell_back_still_reads_as_one(home, monkeypatch):
    refused = _ok(landlock.EXIT_SANDBOX_FAILED, f"{landlock.REFUSED}/x was replaced.")
    for unavailable in ("no kvm here", ""):      # no guest at all, and one that did not start
        monkeypatch.setattr(sandboxprofile, "vm_available", lambda why=unavailable: why)
        res = microvm.run(
            _jailed({"ro": [str(home / ".local/bin")], "rw": []}, "uv"),
            lambda c: _ok(launch.LAUNCH_FAILED, "no boot") if c[1].endswith("launch.py") else refused,
            mode="permissive", profile=sandboxprofile.UNTRUSTED_INPUT, own_dir=home / "own",
            env={}, cwd=home / "own")
        assert landlock.refusal(res.returncode, res.stderr) == "/x was replaced."
