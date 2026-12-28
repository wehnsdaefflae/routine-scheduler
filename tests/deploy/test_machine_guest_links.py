"""The two networks every user of the guest has to itself (deploy/machine/guest/supervisor/links.py):
the commands that make them, and real ones where this kernel gives them."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from machine_guest_builders import ADDRESSES, REPO, UID

from machine.guest.supervisor import links  # isort: skip
from machine.guest.supervisor.wire import RefusedError  # isort: skip

NAMESPACES = ["unshare", "--user", "--map-root-user", "--mount", "--net"]
#: Two users on the links of a guest whose devices lead nowhere; what each reaches of the other.
_TWO_USERS = """
import json, socket, subprocess, sys, time
from pathlib import Path
from machine.guest.supervisor import links
from machine.guest.supervisor.wire import RefusedError
def run(*argv):
    done = subprocess.run(argv, capture_output=True, text=True)
    if done.returncode and "sysctl" not in argv:     # who may ping names groups we do not have
        raise RefusedError(done.stderr)
subprocess.run(["mount", "-t", "tmpfs", "tmpfs", "/run"], check=True)
links.LINKS.parent.mkdir()
for device in ("eth0", "eth1"):
    run("ip", "link", "add", device, "type", "dummy")
    run("ip", "link", "set", device, "up")
links.LINKS.write_text(json.dumps({"commands": {"device": "eth0", "gateway": "192.0.2.1/25"},
                                   "screens": {"device": "eth1", "gateway": "192.0.2.129/25"}}))
for uid, place in ((1, 2), (2, 3)):
    links.add(uid, {"commands": f"192.0.2.{place}", "screens": f"192.0.2.{128 + place}"}, run,
              links.LINKS)
inside = lambda uid, kind, *argv: subprocess.Popen(
    ["ip", "netns", "exec", links.namespace(uid, kind).name, sys.executable, "-c", *argv],
    stdout=subprocess.PIPE, text=True)
serve = ("import socket, time; s = socket.create_server((\'\', 8000)); print(\'up\', flush=True);"
         "time.sleep(60)")
server = inside(1, "commands", serve)
server.stdout.readline()
knock = ("import socket, sys\\nfor at in (\'127.0.0.1\', \'192.0.2.2\'):\\n"
         " try: socket.create_connection((at, 8000), 1); print(\'reached\', end=\' \')\\n"
         " except OSError: print(\'closed\', end=\' \')").replace("\\\\n", chr(10))
found = {f"{uid} {kind}": inside(uid, kind, knock).communicate()[0].split()
         for uid, kind in ((1, "commands"), (2, "commands"), (1, "screens"))}
server.kill()
links.remove(1, run)
links.add(1, {"commands": "192.0.2.2", "screens": "192.0.2.130"}, run, links.LINKS)
print(json.dumps(found))
"""


def _guest(tmp_path):
    told = tmp_path / "links.json"
    told.write_text(json.dumps({"commands": {"device": "eth0", "gateway": "192.0.2.1/25"},
                                "screens": {"device": "eth1", "gateway": "192.0.2.129/25"}}))
    return told


def test_each_network_has_its_own_device_on_its_own_link(tmp_path, monkeypatch):
    monkeypatch.setattr(links, "NAMESPACES", tmp_path)
    ran: list[str] = []
    links.add(UID, ADDRESSES, lambda *argv: ran.append(" ".join(argv)), _guest(tmp_path))
    made = [command for command in ran if "macvlan" in command]
    assert made == [
        f"ip link add link {device} name net0 address {mac} netns {kind}-{UID} type macvlan mode private"
        for device, mac, kind in (("eth0", "52:54:00:d5:02:02", "commands"),
                                  ("eth1", "52:54:00:d5:03:82", "screens"))]
    assert f"ip -n screens-{UID} address add 192.0.2.130/25 dev net0" in ran
    assert sum("disable_ipv6=1" in command for command in ran) == 2


@pytest.mark.parametrize("bad", ["192.0.2.1", "192.0.2.0", "192.0.2.127", "192.0.2.130", "x"])
def test_an_address_that_is_no_users_on_the_link_is_refused(tmp_path, monkeypatch, bad):
    monkeypatch.setattr(links, "NAMESPACES", tmp_path)
    with pytest.raises(RefusedError):
        links.add(UID, {**ADDRESSES, "commands": bad}, lambda *_: None, _guest(tmp_path))


def test_no_user_reaches_anothers_localhost_or_address_nor_a_screen_its_commands():
    done = subprocess.run([*NAMESPACES, sys.executable, "-c", _TWO_USERS], capture_output=True,
                          text=True, check=False, timeout=60,
                          env={**os.environ, "PYTHONPATH": str(REPO / "deploy")})
    if done.returncode and ("Operation not permitted" in done.stderr
                            or "Permission denied" in done.stderr or "Unknown device" in done.stderr):
        pytest.skip(f"this kernel gives no such networks here: {done.stderr.strip()[-200:]}")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"1 commands": ["reached", "reached"],
                                       "2 commands": ["closed", "closed"],
                                       "1 screens": ["closed", "closed"]}
