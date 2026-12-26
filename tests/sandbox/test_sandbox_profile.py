"""Which util calls the micro-VM is selected for, read off what a util already declares and never off a
flag of its own, what a selected call gets where no guest can run, and the Stats reading of the
selected set. Landlock stays the default for every other call."""

import pytest

from helpers import stats_server, write_usage_stream
from rsched.config.server import ServerConfig
from rsched.readmodels.stats.util_calls import util_stats
from rsched.sandbox import sandboxprofile
from rsched.utils import calltree


def _util(server, name, header):
    d = server.libraries_home / "utils" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.py").write_text(f'"""{name} — a util.\n\nusage: gu {name}\n{header}"""\n'
                               'print("ok")\n', encoding="utf-8")


def _profile(server, name):
    return sandboxprofile.profile_for_needs(
        calltree.util_needs(server.libraries_home, name))


def test_a_selected_call_under_the_default_setting_gets_the_jail(tmp_path):
    """`vm_isolation` is off unless the operator sets it, and an escalation nobody configured is no
    fallback."""
    assert ServerConfig().vm_isolation == "off"
    decided = sandboxprofile.decide(sandboxprofile.UNTRUSTED_INPUT, mode="off", unavailable="")
    assert decided["isolation"] == sandboxprofile.JAIL
    assert decided["fell_back"] is None       # not a fallback: nothing was selected to fall from


def test_a_selected_call_engages_the_vm_and_an_unselected_one_is_untouched():
    """A profiled call gets the micro-VM; everything else keeps the jail and carries no reason,
    because nothing about how it is composed changed."""
    on = sandboxprofile.decide(sandboxprofile.UNTRUSTED_INPUT, mode="permissive", unavailable="")
    assert on == {"isolation": sandboxprofile.MICROVM,
                  "profile": sandboxprofile.UNTRUSTED_INPUT, "fell_back": None}
    authored = sandboxprofile.decide(sandboxprofile.MODEL_AUTHORED_CODE, mode="permissive",
                                     unavailable="")
    assert authored["isolation"] == sandboxprofile.MICROVM
    off = sandboxprofile.decide(None, mode="permissive", unavailable="")
    assert off == {"isolation": sandboxprofile.JAIL, "profile": None, "fell_back": None}


def test_a_selected_call_that_cannot_get_a_guest_falls_back_and_says_why():
    """The fallback carries its reason outward: a silent one would leave an operator believing a
    class of calls is VM-isolated while the jail carries it."""
    decided = sandboxprofile.decide(sandboxprofile.UNTRUSTED_INPUT, mode="permissive",
                                    unavailable="/dev/kvm is absent")
    assert decided["isolation"] == sandboxprofile.JAIL
    assert decided["fell_back"] == "/dev/kvm is absent"


def test_strict_refuses_the_selected_call_instead_of_falling_back():
    """`strict` exists for the operator who wants the hard guarantee, and it refuses on the same
    terms `sandbox: strict` does: it was asked for. An UNSELECTED call is never refused.
    """
    with pytest.raises(sandboxprofile.VmUnavailableError) as exc:
        sandboxprofile.decide(sandboxprofile.UNTRUSTED_INPUT, mode="strict",
                              unavailable="cloud-hypervisor is not installed on this host")
    assert "cloud-hypervisor is not installed on this host" in str(exc.value)
    assert sandboxprofile.decide(None, mode="strict",
                                 unavailable="whatever")["isolation"] == sandboxprofile.JAIL


def test_availability_names_the_missing_piece_rather_than_answering_a_bare_no(tmp_path):
    """Every part has to be on the host and each has been absent at some point, so the probe
    names which one is missing — an operator reading `fell_back` has to be able to act on it.
    A host that has them all answers with the empty phrase.
    """
    missing = tmp_path / "no-kvm"
    assert sandboxprofile.vm_available(which=lambda b: None) == (
        "cloud-hypervisor is not installed on this host")
    assert sandboxprofile.vm_available(
        which=lambda b: "/x" if b == "cloud-hypervisor" else None) == (
        "virtiofsd is not installed on this host")
    assert "no hardware virtualization" in sandboxprofile.vm_available(
        which=lambda b: "/x", kvm=missing)
    guest, net = tmp_path / "guest", tmp_path / "net"
    guest.mkdir()
    net.mkdir()
    (net / "eth0").mkdir()
    probe = {"which": lambda b: "/x", "kvm": tmp_path, "guest": guest, "net_dir": net}
    assert "no vmlinuz" in sandboxprofile.vm_available(**probe)
    (guest / "vmlinuz").write_bytes(b"k")
    (guest / "initramfs.cpio.gz").write_bytes(b"i")
    assert "no guest network links" in sandboxprofile.vm_available(**probe)
    (net / "rsvm0").mkdir()
    assert sandboxprofile.vm_available(**probe) == ""
    assert sandboxprofile.taps(net) == ["rsvm0"]


def test_an_unknown_setting_is_read_as_off_rather_than_as_permission():
    """A garbled setting must not silently ENABLE an escalation; `off` is the safe direction."""
    assert sandboxprofile.decide(sandboxprofile.UNTRUSTED_INPUT, mode="enabled",
                                 unavailable="")["isolation"] == sandboxprofile.JAIL


def test_the_reading_says_whether_the_escalation_is_actually_in_force(monkeypatch):
    """`effective` is what a selected call gets on THIS host, so a jail quietly carrying every
    selected call does not read like a guest engaging."""
    monkeypatch.setattr(sandboxprofile, "vm_available", lambda **kw: "")
    assert sandboxprofile.effective(sandboxprofile.UNTRUSTED_INPUT, mode="permissive") == {
        "mode": "permissive", "in_force": True, "isolation": sandboxprofile.MICROVM,
        "fell_back": None}
    # Configured off: not in force, and NOT a fallback — nothing was selected to fall from.
    off = sandboxprofile.effective(sandboxprofile.UNTRUSTED_INPUT, mode="off")
    assert off["in_force"] is False and off["fell_back"] is None


def test_the_reading_exposes_a_fallback_and_a_strict_refusal_by_name(monkeypatch):
    """Both failure shapes are visible and distinguishable: `permissive` reports the jail WITH
    the missing piece named, `strict` reports that the call would be refused outright.
    """
    monkeypatch.setattr(sandboxprofile, "vm_available",
                        lambda **kw: "virtiofsd is not installed on this host")
    lax = sandboxprofile.effective(sandboxprofile.UNTRUSTED_INPUT, mode="permissive")
    assert lax == {"mode": "permissive", "in_force": False, "isolation": sandboxprofile.JAIL,
                   "fell_back": "virtiofsd is not installed on this host"}
    strict = sandboxprofile.effective(sandboxprofile.UNTRUSTED_INPUT, mode="strict")
    assert strict["isolation"] == "refused" and strict["in_force"] is False
    assert "virtiofsd" in strict["fell_back"]


def test_net_without_a_credential_is_the_untrusted_input_profile(tmp_path):
    """The whole criterion: the call opens the network and declares no secret, so there is
    no counterparty the operator chose on the other end of it.
    """
    server = stats_server(tmp_path)
    _util(server, "scrape", "net: outbound\n")
    assert _profile(server, "scrape") == sandboxprofile.UNTRUSTED_INPUT


def test_a_credentialed_net_call_is_not_selected(tmp_path):
    """A credentialed util speaks to the operator's own account, a counterparty the operator chose,
    and a guest could not serve it without the secret."""
    server = stats_server(tmp_path)
    _util(server, "mailbox", "net: outbound\nsecrets: GMAIL_APP_PASSWORD\n")
    assert _profile(server, "mailbox") is None


def test_a_private_session_directory_counts_as_a_credential(tmp_path):
    """A credential is not always an environment variable: a util declaring `fs: rw $…_SESSION_DIR`
    keeps a signed-in account in that directory, so its counterparty is chosen too."""
    server = stats_server(tmp_path)
    _util(server, "chatter", "net: outbound\nfs: roots, rw $CHATTER_SESSION_DIR\n")
    needs = calltree.util_needs(server.libraries_home, "chatter")
    assert not needs.secrets, "the point of this case is a util declaring NO secrets: name"
    assert needs.fs_paths, "the private path is what carries the session"
    assert _profile(server, "chatter") is None


def test_granted_roots_alone_do_not_exclude_a_call(tmp_path):
    """`fs: roots` names the run's own files, which the jail already bounds. Only a PRIVATE path the
    util keeps across calls carries a session, so excluding on `roots` would empty the selected
    set."""
    server = stats_server(tmp_path)
    _util(server, "rooted-fetcher", "net: outbound\nfs: roots\n")
    needs = calltree.util_needs(server.libraries_home, "rooted-fetcher")
    assert needs.fs_roots and not needs.fs_paths
    assert _profile(server, "rooted-fetcher") == sandboxprofile.UNTRUSTED_INPUT


def test_a_local_call_is_not_selected(tmp_path):
    """No network, no untrusted input: the bytes are the operator's own files and the
    Landlock jail already bounds which of them are visible.
    """
    server = stats_server(tmp_path)
    _util(server, "grepper", "net: none\nfs: roots\n")
    assert _profile(server, "grepper") is None
    _util(server, "undeclared", "tags: misc\n")
    assert _profile(server, "undeclared") is None


def test_the_profile_is_resolved_transitively_so_no_declaration_can_be_forgotten(tmp_path):
    """The profile is a property of the CALL: `net` and `secrets` resolve across the `calls:` graph,
    because the whole call tree runs in one jail and one environment. A caller of a net sibling is
    selected; a caller of a credentialed one is not."""
    server = stats_server(tmp_path)
    _util(server, "fetcher", "net: outbound\n")
    _util(server, "mailer", "net: outbound\nsecrets: GMAIL_APP_PASSWORD\n")
    _util(server, "quiet-caller", "calls: fetcher\n")
    _util(server, "credentialed-caller", "calls: mailer\n")
    assert _profile(server, "quiet-caller") == sandboxprofile.UNTRUSTED_INPUT
    assert _profile(server, "credentialed-caller") is None


def test_an_optional_secret_still_counts_as_a_credential(tmp_path):
    """An optional secret is still a declared one: on the call that has it, the util speaks to a
    chosen account."""
    server = stats_server(tmp_path)
    _util(server, "maybe-keyed", "net: outbound\nsecrets: NANO_GPT_API_KEY?\n")
    needs = calltree.util_needs(server.libraries_home, "maybe-keyed")
    assert needs.secrets, "an optional secret must still be a declared secret"
    assert _profile(server, "maybe-keyed") is None


def test_the_model_authored_profile_is_named_but_never_derived_from_a_header(tmp_path):
    """The second profile is a CALL SITE, the selftest of code the model just wrote. The same source
    is ordinary library code a minute later, so no header may yield it."""
    server = stats_server(tmp_path)
    for header in ("net: outbound\n", "net: none\n", "calls: whatever\n", "tags: x\n"):
        _util(server, "authored", header)
        assert _profile(server, "authored") != sandboxprofile.MODEL_AUTHORED_CODE
    assert sandboxprofile.MODEL_AUTHORED_CODE == "model-authored-code"


def test_the_stats_reading_marks_the_selected_utils_and_leaves_the_rest_unmarked(tmp_path):
    """The per-util rows carry the profile beside the util's real call counts; an unselected util
    reads None."""
    server = stats_server(tmp_path)
    _util(server, "scrape", "net: outbound\n")
    _util(server, "mailbox", "net: outbound\nsecrets: GMAIL_APP_PASSWORD\n")
    _util(server, "grepper", "net: none\n")
    rows = {r["name"]: r for r in util_stats(server)["utils"]}
    assert rows["scrape"]["isolation_profile"] == sandboxprofile.UNTRUSTED_INPUT
    assert rows["mailbox"]["isolation_profile"] is None
    assert rows["grepper"]["isolation_profile"] is None


def test_the_cost_of_the_selected_set_is_reported_from_its_own_call_counts(tmp_path):
    """The reading multiplies the SELECTED set's own calls by the per-call cost, never all calls."""
    server = stats_server(tmp_path)
    _util(server, "scrape", "net: outbound\n")
    _util(server, "mailbox", "net: outbound\nsecrets: GMAIL_APP_PASSWORD\n")
    write_usage_stream(server.routines_home, [
        {"run_id": "r:1", "ts": "2026-07-01T07:00:00+00:00",
         "utils": {"scrape": {"ok": 3}, "mailbox": {"ok": 40}}},
    ])
    out = util_stats(server)
    iso = out["isolation"]
    assert iso["profile"] == sandboxprofile.UNTRUSTED_INPUT
    assert iso["utils"] == 1, "only the uncredentialed net util is selected"
    assert iso["calls"] == 3, "the credentialed util's 40 calls are not in the budget"
    assert iso["added_ms_per_call"] == 392
    assert iso["held_mb_per_call"] == 179


def test_a_util_the_library_no_longer_holds_gets_no_profile(tmp_path):
    """A counted name with no header left has no declaration to read and no call left to select."""
    server = stats_server(tmp_path)
    write_usage_stream(server.routines_home, [
        {"run_id": "r:1", "ts": "2026-07-01T07:00:00+00:00",
         "utils": {"vanished": {"ok": 2}}},
    ])
    rows = {r["name"]: r for r in util_stats(server)["utils"]}
    assert rows["vanished"]["in_library"] is False
    assert rows["vanished"]["isolation_profile"] is None
    assert util_stats(server)["isolation"]["utils"] == 0
