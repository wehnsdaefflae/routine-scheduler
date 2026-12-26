"""The credential-store guard resolves the stores once per identity, not once per question, and a store
created, replaced or re-pointed afterwards is still caught: a guard gone stale is a credential leak.
"""

from __future__ import annotations

import pathlib

from rsched.permissions import fsroots


def _count_resolves(monkeypatch, work) -> int:
    """How many `Path.resolve()` calls `work` makes. `resolve` is the realpath syscall chain
    the guard spends its time in, so it is the thing the fix is claimed to reduce.
    """
    calls = []
    original = pathlib.Path.resolve

    def counting(self, *args, **kwargs):
        calls.append(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "resolve", counting)
    work()
    monkeypatch.undo()
    return len(calls)


def test_the_stores_are_resolved_once_and_not_once_per_question(tmp_path, monkeypatch):
    """Asking the guard about many paths must not re-resolve the stores for each one."""
    store = tmp_path / "ssh"
    store.mkdir()
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(store),))
    candidates = [str(tmp_path / f"project-{n}") for n in range(20)]
    fsroots.never_grantable_fs(candidates[0])          # warm, as a live process is

    def ask() -> None:
        for candidate in candidates:
            fsroots.never_grantable_fs(candidate)

    resolves = _count_resolves(monkeypatch, ask)
    # One per candidate (its own written-vs-resolved comparison, which is the question itself)
    # and none for the stores.
    assert resolves == len(candidates), resolves


def test_a_patched_store_constant_still_reaches_the_guard(tmp_path, monkeypatch):
    """The cache is keyed on `never_grantable_stores()` ITSELF and not only on the stores'
    filesystem identity. Both stores here are ABSENT, the one case the identity stamp cannot tell
    apart, so only the names in the key separate the two configurations."""
    first = tmp_path / "ghost-one"
    second = tmp_path / "ghost-two"
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(first),))
    assert fsroots.never_grantable_fs(first)
    assert not fsroots.never_grantable_fs(second)
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(second),))
    assert fsroots.never_grantable_fs(second)
    assert not fsroots.never_grantable_fs(first)


def test_a_store_repointed_at_another_directory_is_guarded_at_its_new_target(
        tmp_path, monkeypatch):
    """The store itself being a symlink is guarded at its TARGET, and re-pointing that link is
    exactly the state change a cached resolution would miss.
    """
    old = tmp_path / "old-vault"
    new = tmp_path / "new-vault"
    old.mkdir()
    new.mkdir()
    store = tmp_path / "credentials"
    store.symlink_to(old)
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(store),))
    assert fsroots.never_grantable_fs(old)
    assert not fsroots.never_grantable_fs(new)
    store.unlink()
    store.symlink_to(new)
    assert fsroots.never_grantable_fs(new)
    assert not fsroots.never_grantable_fs(old)


def test_a_directory_above_a_store_becoming_a_link_is_guarded(tmp_path, monkeypatch):
    """The identity stamp covers every component on the way to a store, not the store alone:
    swapping a PARENT directory for a link moves the store without touching its own name.
    """
    real = tmp_path / "home-a"
    (real / "secrets").mkdir(parents=True)
    other = tmp_path / "home-b"
    (other / "secrets").mkdir(parents=True)
    home = tmp_path / "home"
    home.symlink_to(real)
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(home / "secrets"),))
    assert fsroots.never_grantable_fs(real / "secrets")
    assert not fsroots.never_grantable_fs(other / "secrets")
    home.unlink()
    home.symlink_to(other)
    assert fsroots.never_grantable_fs(other / "secrets")
    assert not fsroots.never_grantable_fs(real / "secrets")
