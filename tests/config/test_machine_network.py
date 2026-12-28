"""The virtual machine's network rule: what an entry may be, and that a rule is never taken in part."""

from __future__ import annotations

import pytest
import yaml

from rsched.config.machine_network import MachineNetwork, canonical_entry
from rsched.config.server import load_server_config


@pytest.mark.parametrize(("written", "canonical"), [
    ("192.0.2.7", "192.0.2.7"),
    ("192.0.2.0/24", "192.0.2.0/24"),
    ("192.0.2.7/32", "192.0.2.7/32"),
    ("0.0.0.0/0", "0.0.0.0/0"),
    ("2001:DB8:0::1", "2001:db8::1"),
    ("2001:db8::/32", "2001:db8::/32"),
    ("Example.ORG", "example.org"),
    ("nas", "nas"),
    ("a-1.example.org", "a-1.example.org"),
])
def test_an_entry_is_an_address_a_range_or_a_host_name(written, canonical):
    assert canonical_entry(written) == canonical


@pytest.mark.parametrize("written", [
    "", " ", "192.0.2.300", "192.0.2", "127.1", "0x7f000001", "010.0.0.1", "192.0.2.7:443",
    "192.0.2.0/33", "192.0.2.0/", "192.0.2.0/255.255.255.0", "192.0.2.0/24/8", "192.0.2.1-9",
    "192.0.2.x", "192.0.2.*", "2130706433",
    "https://example.org", "example.org/path", "example.org:443", "*.example.org", ".example.org",
    "example.org.", "-a.example.org", "a_b.example.org", "exämple.org", "a b", " example.org",
    "a" * 64 + ".org", "a." * 127 + "org", "fe80::1%eth0", "::ffff:192.0.2.7",
])
def test_anything_else_is_refused_and_named(written):
    with pytest.raises(ValueError) as refused:
        canonical_entry(written)
    assert repr(written) in str(refused.value)


def test_an_address_inside_a_range_is_told_both_ways_to_write_it():
    """`192.0.2.7/24` could mean the host or the network, and the two are not the same rule."""
    with pytest.raises(ValueError, match=r"192\.0\.2\.0/24.*192\.0\.2\.7'"):
        canonical_entry("192.0.2.7/24")


def test_every_wrong_entry_is_named_at_once():
    with pytest.raises(ValueError) as refused:
        MachineNetwork(mode="block", entries=["bad_one", "example.org", "EXAMPLE.org", "bad two"])
    said = str(refused.value)
    assert "'bad_one'" in said and "'bad two'" in said and "'EXAMPLE.org' is listed twice" in said


def _load(tmp_path, doc):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return load_server_config(path)


def test_an_instance_that_states_no_rule_reaches_nothing(tmp_path):
    cfg, problems = _load(tmp_path, {})
    assert cfg.machine_network == MachineNetwork(mode="allow", entries=[])
    assert problems == []


def test_the_machines_other_settings_have_a_default(tmp_path):
    cfg, _ = _load(tmp_path, {"machine_max_screens": 6})
    assert (cfg.machine_memory_mb, cfg.machine_idle_suspend_min, cfg.machine_max_screens,
            cfg.machine_fresh_boot_h) == (4096, 5, 6, 24)


@pytest.mark.parametrize(("rule", "named"), [
    ({"mode": "block", "entries": ["192.0.2.0/24", "192.0.2.300"]}, "'192.0.2.300'"),
    ({"mode": "blok", "entries": ["192.0.2.7"]}, "machine_network.mode"),
    ({"entries": ["192.0.2.7"]}, "machine_network.mode"),
    ({"mode": "block", "entires": ["192.0.2.7"]}, "machine_network.entires"),
    ({"mode": "block", "entries": "192.0.2.7"}, "machine_network.entries"),
    (None, "machine_network"),
])
def test_a_rule_that_cannot_be_read_is_unknown_never_partly_in_effect(tmp_path, rule, named):
    """Keeping the good half would open, under `block`, what the bad entry closed; and any default
    mode could turn the list into its opposite. The rest of the file still loads."""
    cfg, problems = _load(tmp_path, {"machine_network": rule, "machine_memory_mb": 8192})
    assert cfg.machine_network is None
    assert cfg.machine_memory_mb == 8192
    assert problems and all("not in effect" in line for line in problems)
    assert any(named in line for line in problems)


@pytest.mark.parametrize(("key", "bad", "default"), [
    ("machine_memory_mb", 512, 4096), ("machine_idle_suspend_min", 0, 5),
    ("machine_max_screens", 0, 3), ("machine_fresh_boot_h", -1, 24)])
def test_a_machine_setting_out_of_bounds_is_reported_and_reads_as_its_default(tmp_path, key, bad,
                                                                             default):
    cfg, problems = _load(tmp_path, {key: bad})
    assert getattr(cfg, key) == default
    assert [line.split(":")[0] for line in problems] == [key]
