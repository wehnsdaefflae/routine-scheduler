"""Every jailed subprocess's env switches Playwright's browser collection off, and no value wins."""

from __future__ import annotations

from rsched.execution import utils_run
from rsched.sandbox import browsercache


def test_with_gc_off_forces_the_switch_over_a_callers_value() -> None:
    """A caller's own `0` loses: inside a jail the collection's verdict is always wrong."""
    env = browsercache.with_gc_off({"PATH": "/bin", browsercache.GC_SWITCH: "0"})
    assert env == {"PATH": "/bin", browsercache.GC_SWITCH: "1"}


def test_scoped_env_carries_the_switch(monkeypatch) -> None:
    """The one env builder behind util, script, shell and gate calls hands the switch on."""
    monkeypatch.delenv(browsercache.GC_SWITCH, raising=False)
    monkeypatch.setattr("rsched.secrets.secrets.load_secrets", dict)
    assert utils_run.scoped_env(set())[browsercache.GC_SWITCH] == "1"
