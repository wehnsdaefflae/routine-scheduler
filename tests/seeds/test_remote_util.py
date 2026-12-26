"""The `remote` util (`util-seed/utils/remote`) without a machine: the binding it reads, what it
ships and how it reads the answer, over a faked connection. What the shipped shell and the on-box
queue DO is `test_remote_jobs.py`.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from seed_utils import load_seed_util


@pytest.fixture
def remote():
    return load_seed_util("remote")


def _answers(monkeypatch, remote, *outs: str) -> list[str]:
    """Stand in for the SSH session: each command gets the next of `outs`, the last one from then
    on. Returns the commands shipped."""
    shipped: list[str] = []

    def run(client, command, timeout, cwd=""):
        shipped.append(command)
        return 0, outs[min(len(shipped), len(outs)) - 1], ""

    monkeypatch.setattr(remote, "connect", lambda machine: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(remote, "run_command", run)
    return shipped


# ------------------------------------------------------------------------------- the binding ---

def test_the_binding_is_read_with_each_machines_key(remote, monkeypatch):
    monkeypatch.setenv("RSCHED_MACHINES", json.dumps([
        {"name": "g", "host": "h", "port": 2222, "has_key": True, "has_host_key": True},
        {"host": "nameless"}]))
    monkeypatch.setenv("RSCHED_MACHINE_KEYS", '{"g": "PEM", "odd": 1}')
    machines = remote.load_machines()
    assert machines == {"g": remote.Machine(name="g", host="h", port=2222, ready=True, key="PEM")}
    assert "PEM" not in repr(machines)
    assert remote.cmd_list(machines)["machines"] == [
        {"name": "g", "host": "h", "user": "", "port": 2222, "description": "", "tags": [],
         "ready": True}]
    with pytest.raises(remote.RemoteError, match=r"'x' is not bound .*available: g"):
        remote.pick(machines, "x")


@pytest.mark.parametrize("raw", ["not json", "", "[1]", "{}"])
def test_an_unreadable_binding_is_no_machine(remote, monkeypatch, raw):
    monkeypatch.setenv("RSCHED_MACHINES", raw)
    assert remote.load_machines() == {}


@pytest.mark.parametrize(("port", "text", "lines"), [
    (22, "ssh-ed25519 AAAA", ["h ssh-ed25519 AAAA"]),
    (2222, "ssh-ed25519 AAAA", ["[h]:2222 ssh-ed25519 AAAA"]),
    (22, "h ssh-rsa BBBB\n\nbad", ["h ssh-rsa BBBB"]),
    (22, "ssh-ed25519 AAAA me@laptop", ["h ssh-ed25519 AAAA"]),
])
def test_a_host_key_is_pinned_from_any_of_its_three_spellings(remote, port, text, lines):
    assert remote.hostkey_lines("h", port, text) == lines


def test_a_machine_that_is_not_set_up_is_refused_by_name(remote):
    with pytest.raises(remote.RemoteError, match="no private key"):
        remote.cmd_pubkey(remote.Machine(name="g"))


def test_the_public_key_line_carries_opensshs_own_fingerprint(remote):
    """github.com's published ed25519 host key and the fingerprint GitHub publishes for it."""
    blob = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
    out = remote.authorized_key(remote.Machine(name="g", user="agent", host="h"),
                                "ssh-ed25519", blob)
    assert out["fingerprint"] == "SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU"
    assert out["authorized_keys_line"] == f"ssh-ed25519 {blob} rsched-g"
    # the only file a box set up by setup-remote-agent-user.sh reads
    assert "/etc/ssh/authorized_keys/agent" in out["install_hint"]


def test_an_unreachable_host_is_dialed_once_not_once_per_key_type(remote, monkeypatch):
    """Each key type is negotiated over a connection of its own, but a host that cannot be
    dialed is unreachable for them all."""
    dials = []

    def refuse(address, timeout):
        dials.append(address)
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr("socket.create_connection", refuse)
    with pytest.raises(remote.RemoteError, match=r"could not reach gpu\.lan:22: .*refused"):
        remote.cmd_scan_host("gpu.lan", 22)
    assert dials == [("gpu.lan", 22)]


def _server_with_an_rsa_key(monkeypatch, *, refused: type[Exception] = EOFError) -> list[str]:
    """paramiko over a server whose one host key is RSA, signed with SHA-2 alone; every other key
    type ends in `refused`. Returns the key types asked for."""
    asked = []

    def transport(_sock):
        options = SimpleNamespace(key_types=())

        def start(timeout):
            asked.extend(options.key_types)
            if options.key_types != ("rsa-sha2-512",):
                raise refused

        return SimpleNamespace(
            get_security_options=lambda: options, start_client=start, close=lambda: None,
            get_remote_server_key=lambda: SimpleNamespace(get_name=lambda: "ssh-rsa",
                                                          get_base64=lambda: "AAAA"))

    monkeypatch.setitem(sys.modules, "paramiko", SimpleNamespace(
        Transport=transport, SSHException=type("SSHException", (Exception,), {})))
    monkeypatch.setattr("socket.create_connection", lambda address, timeout: None)
    return asked


@pytest.mark.parametrize("refused", [EOFError, ValueError])   # ValueError: unknown to paramiko
def test_a_host_with_only_an_rsa_key_is_scanned_by_its_modern_name(remote, monkeypatch, refused):
    asked = _server_with_an_rsa_key(monkeypatch, refused=refused)
    assert remote.cmd_scan_host("h", 22)["host_key"] == "ssh-rsa AAAA"
    assert asked == ["ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384",
                     "ecdsa-sha2-nistp521", "rsa-sha2-512"]


def test_a_reachable_host_with_no_key_to_pin_says_what_was_asked(remote, monkeypatch):
    _server_with_an_rsa_key(monkeypatch)
    monkeypatch.setattr(remote, "SCANNED_KEY_TYPES", ("ssh-ed25519", "ssh-rsa"))
    with pytest.raises(remote.RemoteError, match=r"no host key .*in order: ssh-ed25519, "
                                                 r"ssh-rsa\. .*REACHABLE"):
        remote.cmd_scan_host("h", 22)


# ------------------------------------------------------------------------ the command line ---

def _called(monkeypatch, capsys, remote, *argv: str) -> tuple[int, str, str]:
    monkeypatch.setattr(sys, "argv", ["remote", *argv])
    code = remote.main()
    said = capsys.readouterr()
    return code, said.out, said.err


def _bound(monkeypatch, **entry) -> None:
    monkeypatch.setenv("RSCHED_MACHINES", json.dumps([{"name": "box", "host": "h", **entry}]))


def test_run_is_exec_under_another_name(remote, monkeypatch, capsys):
    _bound(monkeypatch)
    _answers(monkeypatch, remote, "hi\n")
    ran = _called(monkeypatch, capsys, remote, "run", "box", "--command", "echo hi", "--json")
    assert ran == _called(monkeypatch, capsys, remote, "exec", "box", "--command", "echo hi",
                          "--json")
    assert (ran[0], json.loads(ran[1])["command"]) == (0, "exec")


def test_a_call_naming_no_verb_shows_every_verb(remote, monkeypatch, capsys):
    code, out, err = _called(monkeypatch, capsys, remote)
    assert (code, out) == (2, "")
    for verb in ("list", "exec", "submit", "status", "logs", "cancel", "queue", "push", "pull",
                 "scan-host", "pubkey", "test"):
        assert f"gu remote {verb}" in err
    assert "error: a command is required" in err


@pytest.mark.parametrize(("token", "state", "code"), [
    ("exit=0", "done", 0), ("exit=137", "done", 137), ("running", "running", None),
    ("queued", "queued", None), ("nojob", "nojob", None)])
def test_status_prints_one_json_object_with_or_without_the_flag(remote, monkeypatch, capsys,
                                                                token, state, code):
    _bound(monkeypatch)
    _answers(monkeypatch, remote, token + "\n")
    for flag in ([], ["--json"]):
        exit_code, out, _err = _called(monkeypatch, capsys, remote, "status", "box", "--job",
                                       "j1", *flag)
        payload = json.loads(out)
        assert (exit_code, payload["state"], payload["exit"]) == (0, state, code)


# --------------------------------------------------------------------- running one command ---

def _client(out: bytes = b"", err: bytes = b"", *, eof: bool, code: int | None = 0):
    """A paramiko client whose one command has written `out` and `err`; `code` None is a shell
    still running, `eof` False something holding its pipes. Records `sent` and what was closed."""
    buffers = {"out": bytearray(out), "err": bytearray(err)}
    client = SimpleNamespace(sent="", closed=[])

    def take(name: str, n: int) -> bytes:
        chunk = bytes(buffers[name][:n])
        del buffers[name][:n]
        return chunk

    channel = SimpleNamespace(
        recv_ready=lambda: bool(buffers["out"]), recv=lambda n: take("out", n),
        recv_stderr_ready=lambda: bool(buffers["err"]), recv_stderr=lambda n: take("err", n),
        exit_status_ready=lambda: code is not None, recv_exit_status=lambda: code,
        eof_received=eof, close=lambda: client.closed.append("channel"))

    def exec_command(command, timeout):
        client.sent = command
        return None, SimpleNamespace(channel=channel), None

    vars(client).update(exec_command=exec_command, close=lambda: client.closed.append("client"))
    return client


def test_a_command_ends_with_its_shell_even_when_something_holds_the_pipes(remote, monkeypatch):
    """And says so: the caller's launch form is what has to change."""
    monkeypatch.setattr(remote, "_LINGER_S", 0.0)
    client = _client(out=b"PID=4072\n", eof=False)
    code, out, err = remote.run_command(client, "nohup ./train.sh &", 30, cwd="~/work")
    assert (code, out) == (0, "PID=4072\n")
    assert "left a process holding" in err
    assert client.closed == ["channel"]
    # `;`, never `&&`: a trailing `&` must not background the cd with the command
    assert client.sent == (remote.PATH_PREFIX
                           + 'cd "$HOME"/work || exit 1; nohup ./train.sh &')


def test_a_command_that_closes_its_pipes_gets_no_note(remote):
    client = _client(out=b"done\n", eof=True)
    assert remote.run_command(client, "echo done", 30) == (0, "done\n", "")


def test_a_timed_out_exec_reports_what_was_already_printed(remote, monkeypatch):
    client = _client(out=b"PID=4072\n", err=b"warming up\n", eof=False, code=None)
    monkeypatch.setattr(remote, "connect", lambda machine: client)
    payload = remote.cmd_exec(remote.Machine(name="box"), "private command", 0, "")
    assert (payload["exit"], payload["timed_out"]) == (-1, True)
    assert (payload["stdout"], payload["stderr"]) == ("PID=4072\n", "warming up\n")
    for part in ("--timeout 0s", "action timeout_s", "still be running", "remote submit"):
        assert part in payload["error"]
    assert "private command" not in payload["error"]
    assert remote.exit_code(payload) == 1
    assert client.closed == ["client"]


def test_exec_exits_with_the_commands_own_code(remote, monkeypatch):
    monkeypatch.setattr(remote, "connect",
                        lambda machine: _client(out=b"x\n", eof=True, code=7))
    payload = remote.cmd_exec(remote.Machine(name="box"), "false", 5, "")
    assert payload == {"command": "exec", "machine": "box", "exit": 7, "stdout": "x\n",
                       "stderr": "", "truncated": False}
    assert remote.exit_code(payload) == 7


@pytest.mark.parametrize(("budget", "default"),
                         [("120", 105), ("12", 10), ("nope", 120), ("0", 120), (None, 120)])
def test_the_exec_deadline_follows_the_calls_own(remote, monkeypatch, budget, default):
    if budget is None:
        monkeypatch.delenv("RSCHED_UTIL_TIMEOUT_S", raising=False)
    else:
        monkeypatch.setenv("RSCHED_UTIL_TIMEOUT_S", budget)
    assert remote.default_exec_timeout() == default


def test_long_output_keeps_its_head_and_its_tail(remote):
    text, cut = remote.capped("a" * 100 + "z" * 100, cap=100)
    assert cut
    assert text == "a" * 70 + "\n...[100 chars omitted]...\n" + "z" * 30


# ------------------------------------------------------------------------ jobs and the queue ---

def test_the_queue_is_reported_in_the_order_the_box_gave(remote, monkeypatch):
    """The box orders over the whole ROUND, the turns already spent included, and only it knows
    those. funscript's f1 has just run, so voice's v1 is next; re-sorting the waiting tickets
    alone would put funscript back in front."""
    box = [{"holder": "voice", "job": "v1", "submitted": "2026-09-05T10:00:03+00:00", "pgid": 9},
           {"holder": "funscript", "job": "f2", "submitted": "2026-09-05T10:00:01+00:00"},
           {"holder": "funscript", "job": "f3", "submitted": "2026-09-05T10:00:02+00:00"}]
    _answers(monkeypatch, remote, json.dumps(box))
    machine = remote.Machine(name="gpu", exclusive=True)
    shown = remote.cmd_queue(machine, "")
    assert [t["job"] for t in shown["tickets"]] == ["v1", "f2", "f3"]
    assert all(set(t) == set(remote.TICKET_KEYS) for t in shown["tickets"])
    monkeypatch.setenv("RSCHED_ROUTINE", "voice")
    monkeypatch.setattr(remote.uuid, "uuid4", lambda: SimpleNamespace(hex="v1"))
    sub = remote.cmd_submit(machine, "true", "", "", deadline_h=1.0, est_min=5)
    assert (sub["holder"], sub["position"], sub["ahead"]) == ("voice", 1, 0)
    assert [t["job"] for t in sub["queue"]] == ["v1", "f2", "f3"]


def test_a_submit_reports_a_deadline_nothing_enforces(remote, monkeypatch):
    """Where jobs start at once there is no wrapper to end one, and the payload says so."""
    _answers(monkeypatch, remote, "")
    before = datetime.now(UTC)
    out = remote.cmd_submit(remote.Machine(name="box"), "true", "", "", deadline_h=2.5)
    assert (out["deadline_hours"], out["deadline_enforced"]) == (2.5, False)
    granted = datetime.fromisoformat(out["deadline"]) - before
    assert timedelta(hours=2.5) <= granted < timedelta(hours=2.6)


@pytest.mark.parametrize("hours", [0, -1, -0.5, float("nan")])
@pytest.mark.parametrize("exclusive", [False, True])
def test_a_deadline_that_can_never_be_met_is_refused(remote, monkeypatch, hours, exclusive):
    shipped = _answers(monkeypatch, remote, "")
    with pytest.raises(remote.RemoteError, match="--deadline-hours must be positive"):
        remote.cmd_submit(remote.Machine(name="box", exclusive=exclusive), "true", "", "",
                          deadline_h=hours)
    assert shipped == []


@pytest.mark.parametrize("hours", [float("inf"), 1e12])
@pytest.mark.parametrize("exclusive", [False, True])
def test_a_deadline_past_the_calendar_is_refused_before_anything_starts(remote, monkeypatch,
                                                                        hours, exclusive):
    shipped = _answers(monkeypatch, remote, "")
    with pytest.raises(remote.RemoteError, match="--deadline-hours is out of range"):
        remote.cmd_submit(remote.Machine(name="box", exclusive=exclusive), "true", "", "",
                          deadline_h=hours)
    assert shipped == []


def test_a_machine_that_is_not_exclusive_has_no_queue(remote):
    machine = remote.Machine(name="gpu")
    assert remote.cmd_queue(machine, "") == {"command": "queue", "machine": "gpu",
                                             "exclusive": False, "tickets": []}
    with pytest.raises(remote.RemoteError, match="not exclusive"):
        remote.cmd_queue(machine, "j1")


def test_a_job_id_that_is_not_one_never_reaches_a_shell(remote, monkeypatch):
    shipped = _answers(monkeypatch, remote, "")
    machine = remote.Machine(name="gpu", exclusive=True)
    for verb in (remote.cmd_status, remote.cmd_cancel, remote.cmd_queue,
                 lambda m, job: remote.cmd_logs(m, job, 10)):
        with pytest.raises(remote.RemoteError, match="invalid job id"):
            verb(machine, '"; rm -rf ~; "')
    assert shipped == []


@pytest.mark.parametrize(("holder", "name"), [
    ("voice-trainer", "S-voice-trainer-abc.json"), ("../evil", "S-.._evil-abc.json"),
    ("", "S-unknown-abc.json")])
def test_a_ticket_name_never_leaves_the_ticket_directory(remote, holder, name):
    assert remote.ticket_name(holder, "abc", "S") == name


@pytest.mark.parametrize(("result", "ok"), [
    ("cancelled", True), ("cancelled (SIGKILL)", True), ("not running", True),
    ("still_running pgid=4072", False)])
def test_cancel_fails_when_the_job_survived(remote, monkeypatch, result, ok):
    _answers(monkeypatch, remote, result + "\n")
    payload = remote.cmd_cancel(remote.Machine(name="box"), "j1")
    assert (payload["result"], payload["ok"]) == (result, ok)
    assert remote.exit_code(payload) == (0 if ok else 1)
    if not ok:
        assert "STILL RUNNING" in payload["error"]
        assert "ticket" in payload["error"]


# ---------------------------------------------------------------------------- moving files ---

class _Sftp:
    """An SFTP session over a dict: `put` refuses `bad`, `get` writes then fails on request."""

    def __init__(self, mode: int = stat.S_IFREG | 0o644, *, bad: str = "", get_fails: bool = False):
        self.mode, self.bad, self.get_fails = mode, bad, get_fails
        self.dirs: list[str] = []
        self.files: list[str] = []

    def stat(self, path):
        if path not in self.dirs and not path.startswith("data"):
            raise FileNotFoundError(path)
        return SimpleNamespace(st_mode=self.mode)

    def mkdir(self, path):
        self.dirs.append(path)

    def put(self, _local, remote):
        if self.bad and remote.endswith(self.bad):
            raise OSError("disk full")
        self.files.append(remote)

    def get(self, _remote, local):
        with Path(local).open("w", encoding="utf-8") as fh:     # paramiko creates the file first
            if self.get_fails:
                raise OSError("Failure")
            fh.write("REALDATA")


def _over(monkeypatch, remote, sftp: _Sftp):
    monkeypatch.setattr(remote, "session",
                        lambda machine: nullcontext(SimpleNamespace(open_sftp=lambda: sftp)))
    return remote.Machine(name="box")


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "personas"
    for rel in ("a.txt", "b.txt", "nested/c.txt", "nested/deep/d.txt"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x", encoding="utf-8")
    return root


def test_a_tree_is_pushed_parents_first(remote, monkeypatch, tree):
    sftp = _Sftp()
    out = remote.cmd_push(_over(monkeypatch, remote, sftp), f"{tree}{os.sep}", "~/qa/personas/")
    assert sftp.dirs == ["qa/personas", "qa/personas/nested", "qa/personas/nested/deep"]
    assert sftp.files == ["qa/personas/a.txt", "qa/personas/b.txt", "qa/personas/nested/c.txt",
                          "qa/personas/nested/deep/d.txt"]
    assert (out["ok"], out["files"], out["dirs"], out["bytes"]) == (True, 4, 3, 4)
    assert out["uploaded"] == sftp.files


def test_a_push_stops_at_the_first_failure_and_says_what_landed(remote, monkeypatch, tree):
    machine = _over(monkeypatch, remote, _Sftp(bad="b.txt"))
    out = remote.cmd_push(machine, str(tree), "dst")
    assert out["ok"] is False
    assert out["uploaded"] == ["dst/a.txt"]
    assert out["failed"] == {"src": str(tree / "b.txt"), "dest": "dst/b.txt", "error": "disk full"}
    assert out["remaining"] == [str(tree / "nested/c.txt"), str(tree / "nested/deep/d.txt")]
    assert remote.exit_code(out) == 0     # the payload carries the outcome


def test_an_empty_directory_is_still_created(remote, tmp_path):
    (tmp_path / "empty" / "sub").mkdir(parents=True)
    assert remote.plan_push_tree(str(tmp_path / "empty"), "dst") == (["dst", "dst/sub"], [])


def test_a_missing_local_path_is_refused_before_connecting(remote, tmp_path):
    with pytest.raises(remote.RemoteError, match="local path not found"):
        remote.cmd_push(remote.Machine(name="box"), str(tmp_path / "no-such-thing"), "d")


def test_a_pull_creates_the_destination_parent(remote, monkeypatch, tmp_path):
    dest = tmp_path / "a" / "b" / "out.bin"
    out = remote.cmd_pull(_over(monkeypatch, remote, _Sftp()), "data/f.bin", str(dest))
    assert (out["ok"], out["bytes"], out["dest"]) == (True, 8, str(dest))
    assert [p.name for p in dest.parent.iterdir()] == ["out.bin"]


def test_a_pull_into_a_directory_keeps_the_sources_name(remote, tmp_path):
    assert remote.resolve_pull_dest("/remote/name.txt", str(tmp_path)) == str(tmp_path / "name.txt")


def test_a_failed_pull_leaves_the_existing_file_alone(remote, monkeypatch, tmp_path):
    keep = tmp_path / "keep.bin"
    keep.write_text("precious", encoding="utf-8")
    with pytest.raises(OSError, match="Failure"):
        remote.cmd_pull(_over(monkeypatch, remote, _Sftp(get_fails=True)), "data/f", str(keep))
    assert [(p.name, p.read_text(encoding="utf-8")) for p in tmp_path.iterdir()] == [
        ("keep.bin", "precious")]


def test_a_directory_is_refused_with_the_call_that_works(remote, monkeypatch, tmp_path):
    machine = _over(monkeypatch, remote, _Sftp(stat.S_IFDIR | 0o755))
    with pytest.raises(remote.RemoteError, match=r"data/ckpt.*DIRECTORY.*tar czf"):
        remote.cmd_pull(machine, "data/ckpt", str(tmp_path / "out"))
    assert list(tmp_path.iterdir()) == []
