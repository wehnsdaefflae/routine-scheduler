"""The credential stores no grant may reach: the guard names a store, what is inside it and what contains
it, every edge that makes a grant refuses one, and the loader reports and keeps one already on file.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException

from rsched.config import load_routine
from rsched.connections import store as oauth_store
from rsched.core.paths import config_file
from rsched.daemon import push
from rsched.git import ownview
from rsched.permissions import fsroots
from rsched.sandbox.machine import client
from rsched.secrets import store as secrets
from rsched.settings import config_fields
from servers import authed_client, make_test_server

GUARDED = ["~/.config/routine-scheduler", "~/.credentials", "~/.ssh",
           "~/.local/share/rsched-vm/machine"]


def test_the_guard_names_the_stores_and_anything_over_them():
    assert fsroots.guarded_roots(GUARDED) == GUARDED
    assert fsroots.guarded_roots(["~/.ssh/config"]) == ["~/.ssh/config"]
    assert fsroots.guarded_roots(["~"]) == ["~"]          # a grant that CONTAINS one
    assert fsroots.guarded_roots(["~/routines", "~/git-repos/routine-scheduler"]) == []
    assert fsroots.guarded_roots(None) == [] and fsroots.guarded_roots("~/.ssh") == []


def test_the_guard_names_credential_files_not_the_config_directory():
    """The guard refuses a path that IS a store or CONTAINS one, and `config.yaml` beside the
    credential files is neither: it is the instance's ordinary settings, which the routines that
    audit this server read, so the advisory's own advice to narrow a grant to it holds."""
    # The config dir is asked for, never spelled: conftest's `_hermetic_home` redirects
    # RSCHED_CONFIG into the test's tmp dir, and the guard resolves the credential files THERE
    # (that is the point of resolving through `paths.config_file()`). A literal
    # `~/.config/routine-scheduler/...` would be a path this instance does not use.
    config_dir = config_file().parent
    assert fsroots.guarded_roots([str(config_dir / "config.yaml")]) == []
    # …while every credential entry in the same directory stays refused, by name
    for name in fsroots.CONFIG_DIR_CREDENTIALS:
        path = str(config_dir / name)
        assert fsroots.guarded_roots([path]) == [path], name
        # and anything INSIDE one of them: a scoped secrets file, a machine's ssh key
        assert fsroots.guarded_roots([f"{path}/x"]) == [f"{path}/x"], name
    # the directory itself is refused for CONTAINING them, which is what keeps the property
    assert fsroots.guarded_roots([str(config_dir)]) == [str(config_dir)]
    assert fsroots.guarded_roots([str(config_dir.parent)]) == [str(config_dir.parent)]


def test_the_guarded_list_follows_a_relocated_config_dir(tmp_path, monkeypatch):
    """`RSCHED_CONFIG` can move the config dir, and then the credential files are THERE, not
    at the default spelling. The enforcement path resolves them through `paths.config_file()`
    for that reason: a hardcoded tuple would guard a directory this instance does not use and
    leave the live one open."""
    moved = tmp_path / "elsewhere"
    moved.mkdir()
    monkeypatch.setattr("rsched.core.paths.config_file", lambda: moved / "config.yaml")
    stores = fsroots.never_grantable_stores()
    assert str(moved / "secrets.env") in stores
    assert fsroots.guarded_roots([str(moved / "secrets.env")]) == [str(moved / "secrets.env")]
    # the relocated dir's own config.yaml is clean, like the default one
    assert fsroots.guarded_roots([str(moved / "config.yaml")]) == []


def test_every_guarded_config_entry_is_a_name_its_owning_module_still_uses():
    """A credential file named only as a literal in `fsroots.CONFIG_DIR_CREDENTIALS` becomes
    silently GRANTABLE the day its owner renames it, so each entry is checked against the module
    that writes it."""
    owned = {secrets.SECRETS_FILE, secrets.SCOPED_DIR, oauth_store.CONNECTIONS_FILE,
             push._VAPID_FILE, ".mounts", ownview.VIEWS_DIR}
    assert set(fsroots.CONFIG_DIR_CREDENTIALS) == owned, (
        "a credential file was renamed or added without updating the guard: "
        f"{set(fsroots.CONFIG_DIR_CREDENTIALS) ^ owned}")


def test_a_clean_list_is_empty_and_a_non_list_is_too(tmp_path, monkeypatch):
    monkeypatch.setattr(fsroots, "never_grantable_stores", lambda: (str(tmp_path / "creds"),))

    assert fsroots.guarded_roots([str(tmp_path / "a"), str(tmp_path / "b")]) == []
    assert fsroots.guarded_roots("not a list") == []
    assert fsroots.guarded_roots(None) == []


def test_a_list_holding_junk_entries_skips_them_rather_than_raising(tmp_path, monkeypatch):
    """The input is whatever a routine.yaml or a PATCH carried, so a number or a dict among
    the roots is a config problem the loader reports elsewhere — never an exception here.
    """
    store = tmp_path / "creds"
    store.mkdir()
    monkeypatch.setattr(fsroots, "never_grantable_stores", lambda: (str(store),))

    assert fsroots.guarded_roots([7, {"a": 1}, None, str(tmp_path / "ordinary"), str(store)]) == [str(store)]


@pytest.fixture
def web(tmp_path):
    """The console's routine routes over the routines `make_routine` builds."""
    with authed_client(make_test_server(tmp_path)) as client:
        yield client


def _write_roots(routine: Path, key: str, values: list[str]) -> None:
    """Put a grant in the FILE, the way the loader's "already there" case arises."""
    raw = yaml.safe_load((routine / "routine.yaml").read_text(encoding="utf-8"))
    raw[key] = values
    (routine / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")


def test_the_patch_edge_refuses_a_guarded_root_and_says_which(web, make_routine):
    routine = make_routine(slug="auditor")
    for key in ("fs_read_roots", "fs_write_roots"):
        r = web.patch("/api/routines/auditor",
                    json={key: ["~/routines", "~/.config/routine-scheduler"]})
        assert r.status_code == 400, r.text
        assert "~/.config/routine-scheduler" in r.json()["detail"]
        assert "credential store" in r.json()["detail"]
    # …and the clean list still saves
    ok = web.patch("/api/routines/auditor", json={"fs_read_roots": ["~/routines"]})
    assert ok.status_code == 200, ok.text
    saved = yaml.safe_load((routine / "routine.yaml").read_text())
    assert saved["fs_read_roots"] == ["~/routines"]


def test_every_grant_edge_holds_the_same_checks(web, make_routine):
    """ONE enforcer (`config_fields.validate_roots`) serves the routine PATCH, the conversation
    PATCH and the conversation create form, so a RELATIVE root, which would resolve against the
    daemon's working directory, is refused at each and the list comes back tidied."""
    routine = make_routine(slug="auditor")
    r = web.patch("/api/routines/auditor", json={"fs_write_roots": ["data/out"]})
    assert r.status_code == 400 and "not an absolute path" in r.json()["detail"], r.text
    ok = web.patch("/api/routines/auditor",
                 json={"fs_read_roots": ["~/routines/", " ~/routines", "/srv/x"]})
    assert ok.status_code == 200, ok.text
    saved = yaml.safe_load((routine / "routine.yaml").read_text())
    assert saved["fs_read_roots"] == ["~/routines", "/srv/x"]


def test_narrowing_a_guarded_root_the_routine_already_holds_is_accepted(web, make_routine):
    """The guard's own advisory asks the operator to narrow a store a routine already holds, so
    a value strictly INSIDE a grant the file carries is accepted: it reduces what the routine
    reaches. The direction that does not stays refused below."""
    routine = make_routine(slug="configaudit")
    _write_roots(routine, "fs_read_roots", ["~/routines", "~/.config/routine-scheduler"])
    r = web.patch("/api/routines/configaudit",
                json={"fs_read_roots": ["~/routines",
                                        "~/.config/routine-scheduler/config.yaml"]})
    assert r.status_code == 200, r.text
    saved = yaml.safe_load((routine / "routine.yaml").read_text())
    assert saved["fs_read_roots"] == ["~/routines",
                                      "~/.config/routine-scheduler/config.yaml"]


def test_re_sending_a_guarded_root_the_file_already_holds_is_not_refused(web, make_routine):
    """A grant already in the file is the loader's to REPORT and keep, so an edit that merely
    re-sends it changes nothing — and refusing it blocks every unrelated edit to the same list
    for exactly the routines the guard complains about.
    """
    routine = make_routine(slug="configaudit")
    _write_roots(routine, "fs_read_roots", ["~/.config/routine-scheduler/config.yaml"])
    r = web.patch("/api/routines/configaudit",
                json={"fs_read_roots": ["~/.config/routine-scheduler/config.yaml",
                                        "~/routines"]})
    assert r.status_code == 200, r.text
    saved = yaml.safe_load((routine / "routine.yaml").read_text())
    assert saved["fs_read_roots"] == ["~/.config/routine-scheduler/config.yaml", "~/routines"]


def test_a_newly_granted_guarded_root_is_still_refused_on_a_routine_holding_none(
        web, make_routine):
    """An allowance exists only RELATIVE to a grant the
    routine already has. A routine holding no store cannot acquire one through this door.
    """
    routine = make_routine(slug="clean")
    _write_roots(routine, "fs_read_roots", ["~/routines"])
    # config.yaml holds no credential, so it is not in this list: any routine may be granted it
    for value in ("~/.config/routine-scheduler", "~/.config/routine-scheduler/secrets.env",
                  "~/.ssh/id_ed25519"):
        r = web.patch("/api/routines/clean", json={"fs_read_roots": ["~/routines", value]})
        assert r.status_code == 400, f"{value}: {r.text}"
        assert "credential store" in r.json()["detail"]
    # the other LIST is its own grant: holding the store for reads does not open writes
    _write_roots(routine, "fs_read_roots", ["~/.config/routine-scheduler"])
    r = web.patch("/api/routines/clean",
                json={"fs_write_roots": ["~/.config/routine-scheduler/secrets.env"]})
    assert r.status_code == 400, r.text


def test_widening_a_narrowed_guarded_root_back_to_the_store_is_refused(web, make_routine):
    """Narrowing is a one-way door: once the grant is the file inside the store, this edge will
    not take the whole store back, nor a parent of what is held.
    """
    routine = make_routine(slug="configaudit")
    _write_roots(routine, "fs_read_roots", ["~/.config/routine-scheduler/config.yaml"])
    for value in ("~/.config/routine-scheduler", "~/.config"):
        r = web.patch("/api/routines/configaudit", json={"fs_read_roots": [value]})
        assert r.status_code == 400, f"{value}: {r.text}"
        assert "credential store" in r.json()["detail"]


def test_an_edge_making_the_grant_passes_no_current_so_nothing_is_grantable():
    """The create edges (the conversation composer, a settings pattern) pass no `current`, so
    every guarded value is new there — the allowance cannot be reached by a form making the
    grant for the first time.
    """
    assert config_fields.validate_roots(
        "fs_read_roots", ["~/.config/routine-scheduler/secrets.env"],
        current=["~/.config/routine-scheduler"]) == ["~/.config/routine-scheduler/secrets.env"]
    for current in (None, [], ["~/routines"]):
        with pytest.raises(HTTPException) as caught:
            config_fields.validate_roots("fs_read_roots",
                                         ["~/.config/routine-scheduler/secrets.env"],
                                         current=current)
        assert "credential store" in str(caught.value.detail), current
    # config.yaml holds no credential, so a CREATE edge takes it like any ordinary path
    for current in (None, [], ["~/routines"]):
        assert config_fields.validate_roots(
            "fs_read_roots", ["~/.config/routine-scheduler/config.yaml"],
            current=current) == ["~/.config/routine-scheduler/config.yaml"], current


def test_a_guarded_root_already_in_a_file_is_reported_and_kept(make_routine):
    """Reported and KEPT: a root a routine has been reading must not vanish from under its next
    run. The store is named ABSOLUTELY here because conftest's `_hermetic_home` redirects `~`
    for the config package only — a routine.yaml may carry either spelling, and the guard
    compares resolved paths."""
    routine = make_routine(slug="configaudit")
    _write_roots(routine, "fs_read_roots",
                 ["~/routines", str(Path.home() / ".config" / "routine-scheduler")])
    cfg, problems = load_routine(routine)
    assert cfg is not None
    named = [p for p in problems if "routine-scheduler" in p and "credential store" in p]
    assert named, problems
    assert "fs_read_roots" in named[0]
    assert len(cfg.fs_read_roots) == 2
    assert str(cfg.fs_read_roots[1]).endswith(".config/routine-scheduler")


def test_a_clean_routine_reports_nothing(make_routine):
    routine = make_routine(slug="clean")
    _write_roots(routine, "fs_write_roots", ["~/routines"])
    _cfg, problems = load_routine(routine)
    assert not [p for p in problems if "credential store" in p]


def test_loading_a_config_resolves_no_root(make_routine, monkeypatch):
    """`Path.resolve` is the realpath syscall chain a network mount answers over the wire, and
    the loader runs on the request path of every console poll, so it must not make one (F1049)."""
    routine = make_routine(slug="onmount")
    _write_roots(routine, "fs_read_roots", ["/mnt/does-not-exist/share", "~/routines"])
    _write_roots(routine, "fs_write_roots", ["/mnt/does-not-exist/share/out"])

    resolved: list[str] = []
    original = Path.resolve

    def counting(self, *args, **kwargs):
        resolved.append(str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", counting)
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
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(store),))

    assert fsroots.roots_naming_a_store([str(planted)]) == []
    assert fsroots.reaches_store_only_through_a_link(planted)


def test_a_grant_edge_resolves_the_root_and_refuses_the_link(tmp_path, monkeypatch):
    """`normalize_roots` is the grant edges' judgement and compares the resolved spelling too, so
    a new root aimed at a store through a link is refused there."""
    store = tmp_path / "vault"
    store.mkdir()
    planted = tmp_path / "ordinary"
    planted.symlink_to(store)
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(store),))

    with pytest.raises(fsroots.RootGrantError, match="credential store"):
        fsroots.normalize_roots("fs_read_roots", [str(planted)])


def test_the_written_form_answers_containment_both_ways(tmp_path, monkeypatch):
    """Being cheap must not make it narrower than the question: a path INSIDE a store and a
    directory CONTAINING one are both named, which is what keeps the config dir
    ungrantable while only the files inside it are named."""
    store = tmp_path / "home" / "secrets.env"
    store.parent.mkdir(parents=True)
    store.write_text("x", encoding="utf-8")
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(store),))

    assert fsroots.roots_naming_a_store([str(store)]) == [str(store)]
    assert fsroots.roots_naming_a_store([str(store.parent)]) == [str(store.parent)]
    assert fsroots.roots_naming_a_store([str(tmp_path / "home" / "other")]) == []
    assert fsroots.roots_naming_a_store(None) == []
    assert fsroots.roots_naming_a_store("~/.ssh") == []


def test_the_machines_control_directory_is_guarded_where_the_environment_puts_it(monkeypatch,
                                                                                 tmp_path):
    """Its key authorises every caller, so a run that could read it would run as any routine."""
    monkeypatch.setenv(client.CONTROL_VAR, str(tmp_path / "control"))
    for root in (tmp_path / "control" / "key", tmp_path):
        assert fsroots.guarded_roots([str(root)]) == [str(root)]
    monkeypatch.delenv(client.CONTROL_VAR)
    assert fsroots.guarded_roots([str(client.control_dir())]) == [str(client.control_dir())]
