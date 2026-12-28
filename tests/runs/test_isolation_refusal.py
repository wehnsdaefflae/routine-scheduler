"""Whether a run can have the isolation its routine asks for: what the machine's broker says, and
the stores that would be written from the host and the machine at once."""

from __future__ import annotations

import pytest
import yaml

from machine_runs import machine_runs
from rsched.config import load_routine
from rsched.fleet import sharedstores
from rsched.runs import isolation


@pytest.fixture
def vm(monkeypatch):
    with machine_runs(monkeypatch) as found:
        yield found


def routine(home, slug: str, kind: str, *roots):
    folder = home / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "routine.yaml").write_text(yaml.safe_dump(
        {"slug": slug, "description": "d", "isolation": kind,
         "fs_write_roots": [str(r) for r in roots]}))
    cfg, _ = load_routine(folder)
    assert cfg is not None
    return cfg


def test_a_machine_that_is_ready_or_asleep_takes_the_run_and_is_not_woken(vm):
    cfg = routine(vm.server.routines_home, "alpha", "vm")
    assert isolation.refusal(vm.server, cfg) == ""
    assert vm.world.log == []


def test_each_reason_the_machine_is_not_there_is_named(vm):
    cfg = routine(vm.server.routines_home, "alpha", "vm")
    settings = vm.world.env.control / "settings.json"
    kept = settings.read_text()
    settings.unlink()
    assert "settings" in isolation.refusal(vm.server, cfg)
    settings.write_text(kept)
    vm.world.hypervisor.fail["boot"] = "no kernel"
    for _ in range(2):
        vm.world.run().rest()
    assert "power it off" in isolation.refusal(vm.server, cfg)
    vm.gone()
    said = isolation.refusal(vm.server, cfg)
    assert "does not answer" in said and "`isolation: vm`" in said


def test_a_store_written_from_both_sides_refuses_the_run_in_the_machine(vm):
    home = vm.server.routines_home
    store = sharedstores.stores_home(home) / "pool"
    store.mkdir(parents=True)
    inside, outside = routine(home, "alpha", "vm", store), routine(home, "beta", "landlock", store)
    said = isolation.refusal(vm.server, inside)
    assert str(store) in said and "beta" in said
    assert isolation.refusal(vm.server, outside) == ""
    routine(home, "beta", "vm", store)
    assert isolation.refusal(vm.server, inside) == ""


def test_a_folder_the_other_side_names_by_a_link_is_the_same_folder(vm):
    home = vm.server.routines_home
    (vm.home / "work").mkdir()
    (vm.home / "link").symlink_to(vm.home / "work")
    inside = routine(home, "alpha", "vm", vm.home / "work")
    routine(home, "beta", "landlock", vm.home / "link")
    assert "beta" in isolation.refusal(vm.server, inside)


def test_a_conversation_is_refused_on_either_side(vm):
    """No routine's check looks for a conversation, so the conversation's own must."""
    home = vm.server.routines_home
    store = sharedstores.stores_home(home) / "pool"
    store.mkdir(parents=True)
    routine(home, "alpha", "vm", store)
    talk = routine(vm.server.conversations_home, "c-1", "landlock", store)
    assert "virtual machine" in isolation.refusal(vm.server, talk)


@pytest.mark.parametrize(("mine", "theirs", "refused"), [
    ("work", "work", True), ("work/inner", "work", True), ("work", "work/inner", True),
    ("work", "other", False)])
def test_any_folder_both_may_write_counts_whichever_lies_in_the_other(vm, mine, theirs, refused):
    home = vm.server.routines_home
    inside = routine(home, "alpha", "vm", vm.home / mine)
    routine(home, "beta", "landlock", vm.home / theirs)
    assert bool(isolation.refusal(vm.server, inside)) == refused


def test_a_grant_names_who_writes_there_from_the_other_side(vm):
    """The card's one line; a grant that crosses nothing has none."""
    home = vm.server.routines_home
    routine(home, "beta", "landlock", vm.home / "work")
    routine(home, "gamma", "landlock", vm.home / "work/inner")
    routine(home, "delta", "vm", vm.home / "work")
    asks = routine(vm.server.conversations_home, "c-1", "vm")
    said = isolation.grant_warning(vm.server, asks, [str(vm.home / "work"), str(vm.home / "elsewhere")])
    assert said.startswith(f"{vm.home / 'work'} is also written by beta, gamma, whose commands run in "
                           "the Landlock jail")
    assert "elsewhere" not in said and "delta" not in said
    assert isolation.grant_warning(vm.server, asks, [str(vm.home / "elsewhere")]) == ""
