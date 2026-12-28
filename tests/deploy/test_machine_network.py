"""The two network links of the virtual machine (deploy/machine/broker): the operator's rule as a
filter in both of its modes, and the rule kept in force while names change their addresses."""

from __future__ import annotations

import ipaddress
import os
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy"))

from machine.broker import forwarders, links
from machine.broker.blocked import Blocked
from machine.broker.config import NetworkRule, Settings
from machine.broker.network import Network, lookup, resolve
from machine.broker.wire import RefusalError

import machine_builders

PUBLIC = "203.0.113.9"
GATEWAY = "172.30.7.5"


def _verdict(text: str, *, came: str, to: str, went: str = "eth0") -> str:
    """What the filter does to a new packet from the guest on the tap `came`: its rules, walked."""
    source = {link.tap: link.address(7) for link in links.LINKS}[came]
    chains: dict[str, list[list[str]]] = {}
    for line in text.splitlines():
        if line.startswith("-A "):
            words = line.split()
            chains.setdefault(words[1], []).append(words[2:])

    def matches(words: list[str]) -> bool:
        tests = dict(zip(words[::2], words[1::2], strict=True))
        def device(flag: str, name: str) -> bool:
            want = tests.get(flag, name)
            return name.startswith(want[:-1]) if want.endswith("+") else name == want
        def inside(flag: str, address: str) -> bool:
            return ipaddress.ip_address(address) in ipaddress.ip_network(tests.get(flag, "0.0.0.0/0"))
        return (device("-i", came) and device("-o", went) and inside("-s", source)
                and inside("-d", to) and "--ctstate" not in tests)

    def walk(chain: str) -> str:
        for words in chains[chain]:
            if "SET" not in words and matches(words[:words.index("-j")]):
                target = words[words.index("-j") + 1]
                found = walk(target) if target in chains else target
                if found:
                    return found
        return ""

    return walk("MACHINE-FWD") or "DROP"


@pytest.mark.parametrize(("mode", "listed", "unlisted", "public"), [
    ("allow", "ACCEPT", "REJECT", "REJECT"), ("block", "REJECT", "ACCEPT", "ACCEPT"),
    ("closed", "REJECT", "REJECT", "REJECT")])
def test_commands_reach_what_the_operators_mode_says(mode, listed, unlisted, public):
    text = links.rules(mode, ["198.51.100.0/24", GATEWAY])
    for to, verdict in ((GATEWAY, listed), ("198.51.100.77", listed), ("172.30.7.6", unlisted),
                        (PUBLIC, public)):
        assert _verdict(text, came="mchcmd", to=to) == verdict, to


@pytest.mark.parametrize("mode", links.MODES)
def test_screens_reach_the_internet_and_nothing_private_whatever_the_rule(mode):
    text = links.rules(mode, [GATEWAY, PUBLIC])
    assert _verdict(text, came="mchscr", to="198.51.100.77") == "ACCEPT"
    assert _verdict(text, came="mchscr", to=PUBLIC) == "ACCEPT"
    for private in (GATEWAY, "192.168.1.1", "10.0.0.1", "100.64.0.1", "169.254.169.254",
                    "127.0.0.1"):
        assert _verdict(text, came="mchscr", to=private) == "DROP", private


def test_no_mode_lets_one_user_or_one_link_reach_the_other():
    for mode in links.MODES:
        text = links.rules(mode, ["0.0.0.0/0"])
        for came in links.LINKS:
            for went in links.LINKS:
                assert _verdict(text, came=came.tap, went=went.tap, to=went.address(8)) == "DROP"


def test_what_the_rule_refuses_is_written_down_and_answered():
    """And nothing else is: what the screens may never reach is not the rule's doing."""
    lines = links.rules("allow", [GATEWAY]).splitlines()
    assert [line for line in lines if line.startswith("-A MACHINE-NO")] == [
        "-A MACHINE-NO -j SET --add-set machine-blocked src,dst,dst --exist",
        "-A MACHINE-NO -j REJECT --reject-with icmp-admin-prohibited"]
    assert [line for line in lines if line.endswith("-j MACHINE-NO")] == [
        "-A MACHINE-CMD -j MACHINE-NO"]


def test_what_was_written_down_is_taken_once_with_its_time():
    ran = []

    def run(argv, text=None):
        ran.append(" ".join(argv[1:]))
        return ("create machine-blocked-read hash:ip,port,ip family inet timeout 86400\n"
                "add machine-blocked-read 192.168.249.7,tcp:443,203.0.113.9 timeout 86390\n"
                "add machine-blocked-read 192.168.249.8,icmp:8/0,198.51.100.1 timeout 86400\n")

    assert list(links.take_blocked(run, lambda: 1000.0)) == [
        {"from": "192.168.249.7", "to": "203.0.113.9", "port": "tcp 443", "at": 990.0},
        {"from": "192.168.249.8", "to": "198.51.100.1", "port": "icmp 8/0", "at": 1000.0}]
    assert ran == ["swap machine-blocked machine-blocked-read", "save machine-blocked-read",
                   "flush machine-blocked-read"], "nothing falls between two readings"


def test_a_rule_is_replaced_in_one_step_and_lets_only_dns_into_the_container():
    text = links.rules("block", [])
    assert text.startswith("*filter\n:FORWARD DROP [0:0]\n") and text.endswith("COMMIT\n")
    inward = [line for line in text.splitlines() if line.startswith("-A MACHINE-IN")]
    assert [line.split("-A MACHINE-IN ")[1] for line in inward[1:]] == [
        *(f"-i {tap} -d {gateway}/32 -p {proto} --dport 53 -j ACCEPT"
          for tap, gateway in (("mchcmd", "192.168.249.1"), ("mchscr", "192.168.249.129"))
          for proto in ("udp", "tcp")),
        "-j DROP"], "the commands may not ask the forwarder that answers everything"


@pytest.mark.parametrize("bad", ["198.51.100.1/24", "example.org", "2001:db8::1", "-j ACCEPT"])
def test_only_addresses_become_rules(bad):
    with pytest.raises(ValueError):
        links.rules("allow", [bad])


def test_the_links_come_up_closed_before_anything_is_forwarded():
    ran: list[tuple[list[str], str | None]] = []
    links.bring_up("operator", lambda argv, text=None: ran.append((argv, text)))
    commands = [" ".join(argv) for argv, _ in ran]
    filled = next(i for i, (_, text) in enumerate(ran) if text)
    assert ran[filled][1] == links.rules("closed", [])
    assert filled < commands.index("iptables -A FORWARD -j MACHINE-FWD")
    assert "ip tuntap add dev mchcmd mode tap user operator" in commands
    for tap, mac in (("mchcmd", "52:54:00:d5:00:01"), ("mchscr", "52:54:00:d5:00:02")):
        assert f"ip link set {tap} address {mac}" in commands, "a snapshot outlives the container"
    assert "ip addr replace 192.168.249.1/25 dev mchcmd" in commands
    made = next(i for i, command in enumerate(commands) if "create machine-blocked " in command)
    assert made < filled, "a rule that names a set which is not there is not taken"
    assert "ip6tables -P FORWARD DROP" in commands
    assert not any(" -F" in command for command in commands), "Docker's resolver has rules here"


# ---- the names it answers ---------------------------------------------------------------------


def test_under_an_allow_list_a_question_about_another_name_goes_nowhere(tmp_path):
    """Data travels in the name that is asked for, to whoever answers for it."""
    conf = tmp_path / "resolv.conf"
    conf.write_text("# made by docker\nnameserver 127.0.0.11\noptions ndots:0\n")
    listed = forwarders.words(links.COMMANDS, ["gateway.example.org"], conf)
    assert "--no-resolv" in listed and not any("--resolv-file" in word for word in listed)
    assert [w for w in listed if w.startswith("--server")] == [
        "--server=/gateway.example.org/127.0.0.11"]
    nothing = forwarders.words(links.COMMANDS, (), conf)
    assert "--no-resolv" in nothing and not any(w.startswith("--server") for w in nothing)
    assert "--address=/machine/127.0.1.1" in nothing, "the guest's own name is not blocked"
    assert f"--resolv-file={conf}" in forwarders.words(links.SCREENS, None, conf)
    conf.write_text("")
    with pytest.raises(OSError, match="no name server"):
        forwarders.words(links.COMMANDS, ["gateway.example.org"], conf)


def test_a_forwarder_is_replaced_when_its_names_change_and_missed_when_it_ends():
    asked: list[tuple[str, list[str] | None]] = []

    def compose(link, only):
        asked.append((link.tap, None if only is None else list(only)))
        return ["sleep", "60", *(["1"] * len(only or ()))]

    both = forwarders.Forwarders(compose)
    both.start()
    assert asked == [("mchscr", None), ("mchcmd", [])]
    try:
        first = both._running[links.COMMANDS]
        both.follow("closed", ["a.example"])
        assert both._running[links.COMMANDS] is first and asked[-1] == ("mchcmd", [])
        both.follow("allow", ["a.example"])
        assert first.poll() is not None and asked[-1] == ("mchcmd", ["a.example"])
        both.follow("block", ["a.example"])
        assert asked[-1] == ("mchcmd", None)
        both._running[links.SCREENS].kill()
        assert "mchscr" in both.wait(), "one that was replaced is not missed"
    finally:
        for proc in both._running.values():
            proc.kill()


_LOG = """dnsmasq[90]: started, version 2.91 cachesize 150
dnsmasq[90]: 1 192.168.249.7/38743 query[A] pypi.org from 192.168.249.7
dnsmasq[90]: 2 192.168.249.8/111 query[AAAA] a.example from 192.168.249.8
dnsmasq[90]: 1 192.168.249.7/38743 config error is REFUSED (EDE: not ready)
dnsmasq[90]: 2 192.168.249.8/111 forwarded a.example to 127.0.0.11
dnsmasq[90]: 3 192.168.249.7/38744 query[A] evil\\010 [machine] from 192.168.249.7
dnsmasq[90]: 3 192.168.249.7/38744 config error is REFUSED (EDE: not ready)
"""


def test_a_forwarder_tells_whose_question_it_did_not_take_up(capfd):
    """What it says of itself goes on to the container's log, the questions do not."""
    reading, writing = os.pipe()
    refused = forwarders.Refused(reading, lambda: 5.0)
    half = _LOG.index("config error") + 4
    os.write(writing, _LOG[:half].encode())
    assert refused.take() == []
    os.write(writing, _LOG[half:].encode())
    assert refused.take() == [{"from": "192.168.249.7", "to": "pypi.org", "port": "", "at": 5.0}]
    assert refused.take() == []
    os.close(writing)
    assert capfd.readouterr().err == "dnsmasq[90]: started, version 2.91 cachesize 150\n"


def test_what_a_replaced_forwarder_refused_is_not_forgotten():
    def compose(link, only):
        if link is links.SCREENS or only is None or not list(only):
            return ["sleep", "60"]
        return ["bash", "-c", f"printf '%s' '{_LOG}' >&2; sleep 60"]

    both = forwarders.Forwarders(compose)
    both.start()
    try:
        both.follow("allow", ["a.example"])
        machine_builders.until(lambda: both._refused is not None and both._refused._names)
        both.follow("closed", ())
        assert [row["to"] for row in both.take_refused()] == ["pypi.org"]
    finally:
        for proc in both._running.values():
            proc.kill()


# ---- what is known of it ------------------------------------------------------------------------


def test_a_command_hears_what_was_blocked_while_it_ran_and_the_operator_everything():
    rows: list[dict] = []
    clock = machine_builders.Clock()

    def read() -> list[dict]:
        out, rows[:] = list(rows), []
        return out

    def seen(address: str, to: str, port: str = "") -> None:
        rows.append({"from": address, "to": to, "port": port, "at": clock.now})

    blocked = Blocked(read, clock)
    blocked.holds("192.168.249.7", "routines/alpha")
    seen("192.168.249.7", "before.example")
    begun = blocked.mark()
    seen("192.168.249.7", "203.0.113.9", "tcp 443")
    seen("192.168.249.9", "nobody.example")
    assert blocked.since(begun, "routines/alpha") == ["203.0.113.9 (tcp 443)"]
    assert blocked.since(begun, "routines/beta") == []
    seen("192.168.249.7", "late.example")
    blocked.holds("192.168.249.7", "routines/beta")
    clock.now += 1
    seen("192.168.249.7", "new.example")
    shown = [(row["user"], row["to"]) for row in blocked.describe()]
    assert shown[0] == ("routines/beta", "new.example")
    assert ("routines/alpha", "late.example") in shown, "the address had another holder"
    clock.now += 25 * 3600
    assert blocked.describe() == []


def test_a_reading_that_fails_is_said_and_stops_no_command():
    def read() -> list[dict]:
        raise RefusalError("refused", "ipset is gone")

    blocked = Blocked(read, machine_builders.Clock())
    assert blocked.since(blocked.mark(), "routines/alpha") == [] and blocked.error == "ipset is gone"


def test_a_name_that_leaves_the_rule_is_no_longer_answered(keeper):
    network, kernel, _clock, names, rule = keeper
    names["a.example"] = {"192.0.2.7"}
    rule["now"] = NetworkRule("allow", ("192.0.2.7", "a.example"))
    network.refresh()
    rule["now"] = NetworkRule("allow", ("192.0.2.7",))
    network.refresh()
    assert kernel.names == [["a.example"], []], "although the addresses are the same"


# ---- the rule in force ------------------------------------------------------------------------


class _Kernel:
    """The root helper as the rule's keeper sees it."""

    def __init__(self) -> None:
        self.rules: list[tuple[str, list[str]]] = []
        self.names: list[list[str]] = []
        self.refuses = ""

    def firewall(self, mode: str, addresses, names) -> None:
        if self.refuses:
            raise RefusalError("refused", self.refuses)
        self.rules.append((mode, list(addresses)))
        self.names.append(list(names))


@pytest.fixture
def keeper():
    """A `Network` with its world: the rule, the names' addresses and the clock are the test's."""
    kernel, clock = _Kernel(), machine_builders.Clock()
    names: dict[str, set[str] | None] = {}
    rule = {"now": NetworkRule("allow", ())}

    def settings() -> Settings:
        if rule["now"] is None:
            raise RefusalError("refused", "the settings cannot be read")
        return Settings(4096, 5, 3, 24, rule["now"])

    network = Network(settings, kernel, clock, lambda name: names.get(name, set()))
    return network, kernel, clock, names, rule


def test_a_rule_is_resolved_and_what_has_no_effect_is_named():
    rule = NetworkRule("allow", ("192.0.2.7", "2001:db8::/32", "a.example", "gone.example"))
    found = resolve(rule, lambda name: {"192.0.2.8"} if name == "a.example" else set())
    assert found.addresses == {"192.0.2.7", "192.0.2.8"}
    assert (found.unresolved, found.without_effect) == (["gone.example"], ["2001:db8::/32"])


@pytest.mark.parametrize(("mode", "kept"), [("allow", ["192.0.2.2"]),
                                            ("block", ["192.0.2.1", "192.0.2.2"])])
def test_a_name_that_moved_is_followed_and_a_blocked_address_stays_blocked(keeper, mode, kept):
    network, kernel, clock, names, rule = keeper
    rule["now"] = NetworkRule(mode, ("a.example",))
    names["a.example"] = {"192.0.2.1"}
    network.refresh()
    network.refresh()
    assert kernel.rules == [(mode, ["192.0.2.1"])], "an unchanged rule is not applied again"
    names["a.example"] = {"192.0.2.2"}
    clock.now += 60
    network.refresh()
    assert kernel.rules[-1] == (mode, kept)


def test_a_blocked_name_nobody_can_look_up_closes_the_link(keeper):
    """Its address would be open. A name that has none is another thing, and so is one that was
    looked up before: what it had stays blocked."""
    network, kernel, clock, names, rule = keeper
    names.update({"nas.example": None, "a.example": {"192.0.2.1"}})
    rule["now"] = NetworkRule("block", ("a.example", "gone.example", "nas.example"))
    with pytest.raises(RefusalError, match=r"nas\.example$"):
        network.refresh()
    assert kernel.rules == [("closed", [])] and "nas.example" in network.describe()["error"]
    names["nas.example"] = {"192.0.2.9"}
    network.refresh()
    assert kernel.rules[-1] == ("block", ["192.0.2.1", "192.0.2.9"])
    names["nas.example"] = None
    clock.now += 60
    network.refresh()
    assert kernel.rules[-1] == ("block", ["192.0.2.1", "192.0.2.9"])
    rule["now"] = NetworkRule("allow", ("a.example", "nas.example"))
    network.refresh()
    assert kernel.rules[-1] == ("allow", ["192.0.2.1"]), "what is not known is closed already"


@pytest.mark.parametrize(("failure", "found"), [
    (socket.gaierror(socket.EAI_NONAME, "unknown"), set()),
    (socket.gaierror(socket.EAI_AGAIN, "try again"), None), (TimeoutError(), None)])
def test_no_answer_is_not_the_answer_that_there_is_no_address(monkeypatch, failure, found):
    def fails(*_args):
        raise failure

    monkeypatch.setattr("machine.broker.network.socket.getaddrinfo", fails)
    assert lookup("nas.example") == found


def test_a_rule_that_cannot_be_read_closes_the_link(keeper):
    network, kernel, _clock, _names, rule = keeper
    rule["now"] = NetworkRule("block", ("192.0.2.1",))
    network.refresh()
    rule["now"] = None
    with pytest.raises(RefusalError):
        network.refresh()
    assert kernel.rules[-1] == ("closed", [])
    seen = network.describe()
    assert (seen["applied"], seen["error"]) == (False, "the settings cannot be read")


def test_a_rule_the_kernel_did_not_take_is_tried_again(keeper):
    network, kernel, _clock, _names, _rule = keeper
    kernel.refuses = "iptables-restore: line 7 failed"
    with pytest.raises(RefusalError, match="line 7"):
        network.refresh()
    assert network.describe()["applied"] is False
    kernel.refuses = ""
    network.refresh()
    assert network.describe() == {"applied": True, "mode": "allow", "entries": 0, "unresolved": [],
                                  "without_effect": [], "error": ""}
