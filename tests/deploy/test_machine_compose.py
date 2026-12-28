"""The machine's container as compose, its Dockerfile and its entrypoint declare it, read as files,
and the entrypoint's life with its two processes, run with stand-ins."""

from __future__ import annotations

import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

from compose_files import DEFAULT_ENV, INSTANCE_ENV, REPO, binds, guides_override, resolved
from dockerfiles import stages_of

DEPLOY = REPO / "deploy"
ENTRYPOINT = DEPLOY / "machine" / "entrypoint.sh"
DOCKERFILE = DEPLOY / "Dockerfile.machine"
HOME = INSTANCE_ENV["RSCHED_CONTAINER_HOME"]
CHECKOUT = "git-repos/routine-scheduler"
CONTROL = ".local/share/rsched-vm/machine"
#: What the container has for itself, and no user of the machine can be given.
OWN = {f"{HOME}/machine", f"{HOME}/{CONTROL}", f"{HOME}/{CHECKOUT}"}
ROOTS = f"{HOME}/git-repos/project-a:{HOME}/git-repos/project-b"


@pytest.fixture(params=["tracked", "workspaces"])
def services(request) -> dict:
    """The tracked file alone, and with the workspaces the guide's example adds to it."""
    env, override = INSTANCE_ENV, ""
    if request.param == "workspaces":
        env, override = {**env, "RSCHED_WORKSPACE_ROOTS": ROOTS}, guides_override()
    return resolved(env, override)["services"]


def _binds(spec: dict) -> set[tuple[str, str, bool]]:
    return {(b["source"], b["target"], bool(b.get("read_only"))) for b in binds(spec)}


def _shared(services: dict) -> set[tuple[str, str, bool]]:
    return {b for b in _binds(services["machine"])
            if b[1] not in OWN and not b[1].startswith("/etc/")}


def test_what_a_user_may_be_given_is_mounted_as_the_engine_has_it(services):
    """A wider mode here would let a routine write in the machine what its jail keeps from it."""
    engine = _binds(services["rsched"])
    assert not _shared(services) - engine
    targets = {t for _, t, _ in _shared(services)}
    beneath = {b for b in engine if b[2] and any(b[1].startswith(t + "/") for t in targets)}
    assert beneath <= _shared(services), "read-only for the engine and writable here"


def test_the_share_roots_are_exactly_the_mirrored_folders(services):
    roots = services["machine"]["environment"]["MACHINE_SHARE_ROOTS"].split(":")
    targets = {t for _, t, _ in _shared(services)}
    top = {t for t in targets if not any(t.startswith(o + "/") for o in targets)}
    assert set(roots) == top and len(roots) == len(top)


def test_no_secret_of_the_instance_is_among_the_share_roots(services):
    """The configuration, its secret store and the broker's own key are refused by name."""
    roots = services["machine"]["environment"]["MACHINE_SHARE_ROOTS"].split(":")
    for path in (f"{HOME}/.config/routine-scheduler/secrets.env", f"{HOME}/.credentials/key",
                 f"{HOME}/{CONTROL}/key", f"{HOME}/{CHECKOUT}/.env", f"{HOME}/machine/users.json"):
        assert not any(path.startswith(root + "/") for root in roots), path
    assert not any(".config/routine-scheduler" in t or ".credentials" in t
                   for _, t, _ in _binds(services["machine"]))


def test_what_every_user_sees_is_there_and_the_checkout_cannot_be_written(services):
    env = services["machine"]["environment"]
    assert env["MACHINE_CHECKOUT"] == f"{HOME}/{CHECKOUT}"
    assert env["MACHINE_SYSTEM_SHARES"].split(":") == [
        "/opt/rsched-venv", f"{HOME}/{CHECKOUT}/src/rsched",
        f"{HOME}/.local/share/routine-scheduler-libraries"]
    assert [ro for _, t, ro in _binds(services["machine"]) if t == f"{HOME}/{CHECKOUT}"] == [True]


def test_the_engine_and_the_broker_meet_in_one_folder(services):
    control = [b for b in _binds(services["machine"]) if b[1] == f"{HOME}/{CONTROL}"]
    assert len(control) == 1 and control[0] in _binds(services["rsched"])


def test_the_container_has_its_rights_and_no_more():
    spec = resolved(DEFAULT_ENV)["services"]["machine"]
    assert spec["profiles"] == ["machine"]
    assert spec["security_opt"] == ["apparmor=rsched-machine"], "never unconfined"
    assert set(spec["cap_add"]) == {"SYS_ADMIN", "NET_ADMIN"} and "privileged" not in spec
    assert set(spec["devices"]) == {"/dev/kvm", "/dev/net/tun"}
    assert spec["sysctls"] == {"net.ipv4.ip_forward": "1", "net.ipv4.icmp_ratelimit": "0"}
    assert "ports" not in spec, "the screens are the console relay's alone"
    assert int(spec["stop_grace_period"].removesuffix("s")) >= 90, "a suspend writes gigabytes"
    assert spec["mem_limit"] == "6g"


def test_the_engine_gave_up_the_rights_the_machine_took_over():
    """The whole point of the one machine is that the ENGINE container stops being able to run a
    hypervisor: the per-call micro-VM is gone, so `/dev/kvm`, `/dev/net/tun` and `NET_ADMIN`
    belong to the machine's container alone. Nothing else pins that — the rights test above
    reads the `machine` service — so a later edit or an override could hand them back to the
    engine with every other gate green.
    """
    spec = resolved(DEFAULT_ENV)["services"]["rsched"]
    assert "NET_ADMIN" not in set(spec.get("cap_add") or ())
    assert not {"/dev/kvm", "/dev/net/tun"} & set(spec.get("devices") or ())
    assert "privileged" not in spec


def test_a_host_without_the_machine_needs_none_of_its_settings():
    """Compose interpolates every service on every command, profile or not."""
    env = resolved(DEFAULT_ENV)["services"]["machine"]["environment"]
    assert (env["MACHINE_CPUS"], env["MACHINE_HOME_GB"], env["MACHINE_ROOT_GB"]) == ("2", "16", "12")
    assert "::" not in env["MACHINE_SHARE_ROOTS"]


# ---- the image -----------------------------------------------------------------------------------


def _runs(stage: dict) -> str:
    return "\n".join(args for keyword, args in stage["body"] if keyword == "RUN")


def test_the_guest_and_the_container_are_built_from_the_engines_image():
    """A command finds in the machine the programs it finds in the engine's jail."""
    guest, disk, container = stages_of(DOCKERFILE)
    assert (guest["ref"], guest["name"], container["ref"]) == ("engine", "guest", "engine")
    assert disk["name"] == "disk"
    build = resolved(DEFAULT_ENV)["services"]["machine"]["build"]
    assert build["additional_contexts"] == {"engine": "service:rsched"}


def test_the_guest_holds_what_the_units_and_the_supervisor_name():
    guest = stages_of(DOCKERFILE)[0]
    copies = [args.split() for keyword, args in guest["body"] if keyword == "COPY"]
    assert ["deploy/machine/guest/", "/usr/local/lib/rsched-machine/machine/guest/"] in copies
    assert ["src/rsched/sandbox/landlock.py", "/usr/local/lib/rsched-machine/landlock.py"] in copies
    text = _runs(guest)
    for file in (DEPLOY / "machine" / "guest" / "system").iterdir():
        assert f"system/{file.name}" in text, f"{file.name} is installed nowhere"
    enabled = re.search(r"systemctl enable ([^&]+)", text)
    assert enabled and set(enabled[1].split()) == {"machine-boot.service",
                                                   "machine-supervisor.service"}


def test_the_image_provides_what_the_broker_boots():
    disk, container = stages_of(DOCKERFILE)[1:]
    for name in ("root.img", "vmlinuz", "initrd.img", "image-id"):
        assert f"/out/{name}" in _runs(disk)
    assert ("COPY", "--from=disk /out/ /opt/machine/") in container["body"]


# ---- the entrypoint ------------------------------------------------------------------------------

#: The broker's stand-in: notes a stop, ends with it; the helper's ends when its file goes.
_PYTHON = """#!/bin/bash
case "$*" in
  *"machine.broker helper") echo "helper $(id -un)" >> "$LOG"
    while [ -e "$LOG.helper" ]; do sleep 0.05; done; exit 7;;
  *"machine.broker serve") echo "broker $PYTHONPATH" >> "$LOG"
    trap 'echo stopped >> "$LOG"; exit 0' TERM
    while [ ! -e "$LOG.fails" ]; do sleep 0.05; done; exit 3;;
  *) echo "door $MACHINE_KEY $*" >> "$LOG"; exec sleep 60;;
esac
"""
_STUBS = {"python3": _PYTHON, "gosu": '#!/bin/bash\nshift; exec "$@"\n',
          "websockify": '#!/bin/bash\necho "websockify $*" >> "$LOG"; exec sleep 60\n',
          "getent": '#!/bin/bash\n[ "$1" = passwd ] && echo "x:x:1000:1000::$HOME:/bin/bash"\n',
          "chown": "#!/bin/bash\n", "groupadd": "#!/bin/bash\n", "usermod": '#!/bin/bash\necho "usermod $*" >> "$LOG"\n'}


@pytest.fixture
def start(tmp_path):
    """The entrypoint in a session of its own, with stand-ins for what needs root or the image."""
    stubs, home, log = tmp_path / "bin", tmp_path / "home", tmp_path / "log"
    stubs.mkdir()
    for name, text in _STUBS.items():
        (stubs / name).write_text(text, encoding="utf-8")
        (stubs / name).chmod(0o755)
    (tmp_path / "user").write_text("operator\n")
    (tmp_path / "log.helper").touch()
    started: list[subprocess.Popen] = []

    def run(confined: str = "rsched-machine (enforce)", device: str = "/dev/null",
            home_set: Path = home) -> subprocess.Popen:
        (tmp_path / "confined").write_text(confined + "\n")
        text = ENTRYPOINT.read_text(encoding="utf-8")
        for real, stand_in in (("/etc/rsched-user", tmp_path / "user"),
                               ("/proc/self/attr/apparmor/current", tmp_path / "confined"),
                               ("/dev/kvm", device), ("/dev/net/tun", "/dev/null")):
            assert real in text
            text = text.replace(real, str(stand_in))
        started.append(subprocess.Popen(
            ["bash", "-c", text], start_new_session=True, text=True, stderr=subprocess.PIPE,
            env={"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(home_set), "LOG": str(log)}))
        return started[-1]

    yield run, log
    for proc in started:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        proc.stderr.close()


def _await(log: Path, *words: str) -> str:
    deadline = time.monotonic() + 15
    while not (log.exists() and all(w in log.read_text() for w in words)):
        assert time.monotonic() < deadline, log.read_text() if log.exists() else "nothing started"
        time.sleep(0.05)
    return log.read_text()


@pytest.mark.parametrize("confined", ["docker-default (enforce)", "unconfined", "",
                                      "rsched-machine (complain)"])
def test_nothing_starts_under_another_apparmor_profile(start, confined):
    run, log = start
    proc = run(confined)
    _, said = proc.communicate(timeout=20)
    assert proc.returncode == 78 and not log.exists()
    assert (confined or "none") in said and "apparmor_parser -r" in said


def test_a_host_without_kvm_is_told_so(start):
    run, log = start
    proc = run(device="/dev/no-such-device")
    _, said = proc.communicate(timeout=20)
    assert proc.returncode == 78 and "virtualisation" in said and not log.exists()


def test_the_broker_runs_as_the_user_beside_its_root_helper(start, tmp_path):
    run, log = start
    run()
    text = _await(log, "helper", "broker /usr/local/lib/rsched-machine", "websockify")
    assert "usermod -aG rsched-venv operator" in text
    assert f"--token-source {tmp_path}/home/machine/run/screens 127.0.0.1:6081" in text
    assert "door" not in text, "the screens' door opened before there was a key"
    control = tmp_path / "home" / CONTROL
    assert stat.S_IMODE(control.stat().st_mode) == 0o700
    (control / "key").write_text("k" * 64 + "\n")
    text = _await(log, "door " + "k" * 64)
    assert "--token-env MACHINE_KEY --map 0.0.0.0:6080=127.0.0.1:6081:screens" in text


def test_a_stop_is_the_brokers_and_the_container_waits_for_it(start, tmp_path):
    run, log = start
    proc = run()
    _await(log, "helper", "broker")
    proc.terminate()
    assert proc.wait(15) == 0
    assert "stopped" in log.read_text() and (tmp_path / "log.helper").exists()


@pytest.mark.parametrize(("ends", "code"), [("helper", 0), ("broker", 3)])
def test_the_container_ends_with_either_process(start, tmp_path, ends, code):
    run, log = start
    proc = run()
    _await(log, "helper", "broker")
    if ends == "helper":
        (tmp_path / "log.helper").unlink()
    else:
        (tmp_path / "log.fails").touch()
    assert proc.wait(15) == code
    assert ("stopped" in log.read_text()) is (ends == "helper"), "the broker was not stopped cleanly"
