"""The config loader's credential-store advisory asks the FILE's own text and resolves nothing,
so a routine whose roots sit on a network mount does not make every console poll pay a round trip
(F1049): resolving each candidate root cost 6.4 s per cold sshfs `lstat` here — a full cold
catalog pass 52.4 s against 9.1 ms warm, re-paid on every memo invalidation — while the advisory
only ever REPORTS, the three doors that refuse (the PATCH edges, a settings pattern, and the jail
assembler, which re-asks where the link case is actually answerable) being untouched.
"""

from __future__ import annotations

import pathlib
from pathlib import Path

import pytest
import yaml

from rsched.config import load_routine
from rsched.permissions import entities, rootgrants


def _roots(routine: Path, key: str, values: list[str]) -> None:
    raw = yaml.safe_load((routine / "routine.yaml").read_text(encoding="utf-8"))
    raw[key] = values
    (routine / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")


def test_the_advisory_still_names_a_store_written_openly(make_routine):
    """What the advisory exists for, unchanged: a store already in a routine.yaml is reported and
    the grant is KEPT, because a root a routine has been reading for months must not vanish from
    under its next run."""
    routine = make_routine(slug="configaudit")
    _roots(routine, "fs_read_roots",
           ["~/routines", str(Path.home() / ".config" / "routine-scheduler")])

    cfg, problems = load_routine(routine)

    assert cfg is not None
    named = [p for p in problems if "routine-scheduler" in p and "credential store" in p]
    assert named, problems
    assert "fs_read_roots" in named[0]
    assert len(cfg.fs_read_roots) == 2


def test_loading_a_config_resolves_no_root(make_routine, monkeypatch):
    """The whole point. `Path.resolve` is the realpath syscall chain a network mount answers over
    the wire, and a cold one cost 6.4 s on this instance's sshfs root — so the loader, which runs
    on the request path of every console poll, must not make one."""
    routine = make_routine(slug="onmount")
    _roots(routine, "fs_read_roots", ["/mnt/does-not-exist/share", "~/routines"])
    _roots(routine, "fs_write_roots", ["/mnt/does-not-exist/share/out"])

    resolved: list[str] = []
    original = pathlib.Path.resolve

    def counting(self, *args, **kwargs):
        resolved.append(str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "resolve", counting)
    cfg, _problems = load_routine(routine)
    monkeypatch.undo()

    assert cfg is not None
    assert [p for p in resolved if "does-not-exist" in p] == [], resolved


def test_a_root_reaching_a_store_only_through_a_link_is_the_jails_question(tmp_path,
                                                                          monkeypatch):
    """The one case the written form cannot see, and the loader could never settle anyway: the
    link may be planted AFTER the config is read, which is why `sandbox.wrap` asks again as it
    compiles the jail — so the advisory says nothing and the jail still drops it."""
    store = tmp_path / "vault"
    store.mkdir()
    planted = tmp_path / "ordinary"
    planted.symlink_to(store)
    monkeypatch.setattr(entities, "NEVER_GRANTABLE", (str(store),))

    assert rootgrants.roots_naming_a_store([str(planted)]) == []
    assert entities.reaches_store_only_through_a_link(planted)


def test_the_patch_edge_still_resolves_and_still_refuses(tmp_path, monkeypatch):
    """The advisory got cheaper; the REFUSALS did not change. `normalize_roots` is the grant
    edges' judgement and still compares both spellings, so a new root aimed at a store through a
    link is refused there as before."""
    store = tmp_path / "vault"
    store.mkdir()
    planted = tmp_path / "ordinary"
    planted.symlink_to(store)
    monkeypatch.setattr(entities, "NEVER_GRANTABLE", (str(store),))

    with pytest.raises(rootgrants.RootGrantError, match="credential store"):
        rootgrants.normalize_roots("fs_read_roots", [str(planted)])


def test_the_written_form_answers_containment_both_ways(tmp_path, monkeypatch):
    """Being cheap must not make it narrower than the question: a path INSIDE a store and a
    directory CONTAINING one are both named, which is what keeps the config dir ungrantable after
    D169 named the files inside it rather than the directory."""
    store = tmp_path / "home" / "secrets.env"
    store.parent.mkdir(parents=True)
    store.write_text("x", encoding="utf-8")
    monkeypatch.setattr(entities, "NEVER_GRANTABLE", (str(store),))

    assert rootgrants.roots_naming_a_store([str(store)]) == [str(store)]
    assert rootgrants.roots_naming_a_store([str(store.parent)]) == [str(store.parent)]
    assert rootgrants.roots_naming_a_store([str(tmp_path / "home" / "other")]) == []
    assert rootgrants.roots_naming_a_store(None) == []
    assert rootgrants.roots_naming_a_store("~/.ssh") == []
