"""The boot migration that brings an instance onto the one virtual machine."""

from __future__ import annotations

import pytest

from rsched.config import changelog, load_routine, load_server_config
from rsched.config.machine_migration import (
    SUPERSEDED,
    migrate_grants,
    migrate_library,
    migrate_server_config,
)
from rsched.core.paths import atomic_write_yaml, read_jsonl, read_yaml, repo_root
from rsched.git import libgit


@pytest.mark.parametrize("written", ['vm_isolation: "off"', "vm_isolation: permissive  # why",
                                     "desktop_broker_url: http://172.30.7.20:8790"])
def test_the_dead_settings_go_and_the_rest_of_the_file_stays_as_written(tmp_path, written):
    path = tmp_path / "config.yaml"
    path.write_text(f"# mine\nport: 8400\n{written}\n# vm_isolation: a remark\nsandbox: strict\n",
                    encoding="utf-8")
    assert migrate_server_config(path)
    assert path.read_text(encoding="utf-8") \
        == "# mine\nport: 8400\n# vm_isolation: a remark\nsandbox: strict\n"
    cfg, problems = load_server_config(path)
    assert (cfg.port, cfg.sandbox) == (8400, "strict")
    assert not [p for p in problems if "unknown" in p]
    assert not migrate_server_config(path)          # a second boot finds nothing


def test_a_config_that_cannot_be_read_does_not_stop_the_boot(tmp_path):
    (tmp_path / "config.yaml").mkdir()
    assert not migrate_server_config(tmp_path / "config.yaml")


@pytest.mark.parametrize("written", [
    "desktop_view_url: >-\n  http://172.30.7.20:6080/vnc.html\n",      # a folded value
    "vm_isolation: >-\n  off\n",                                       # a folded value, retired
    "vm_isolation:\n  - off\n",                                        # a value on its own lines
])
def test_a_value_spread_over_several_lines_leaves_the_file_as_its_owner_wrote_it(tmp_path, written):
    """The rewrite is by LINE, and a line is not a YAML value: cutting the key line out of a
    folded or wrapped value would leave its orphaned remainder behind and make the whole
    document unparseable — and a config that does not parse loads as the DEFAULTS, whose empty
    `token` turns authentication off. Such a file is left exactly as it is, with a warning.
    """
    path = tmp_path / "config.yaml"
    path.write_text(f"port: 8400\n{written}sandbox: strict\n", encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    assert not migrate_server_config(path)
    assert path.read_text(encoding="utf-8") == before
    cfg, _ = load_server_config(path)
    assert (cfg.port, cfg.sandbox) == (8400, "strict")      # still the operator's own settings
    assert cfg.token == load_server_config(path)[0].token   # and never silently the defaults


def test_a_rewrite_that_would_drop_a_neighbouring_setting_is_abandoned(tmp_path):
    """The read-back compares the whole mapping, not just the keys that went: anything else the
    text rewrite changed abandons the migration rather than writing it.
    """
    path = tmp_path / "config.yaml"
    path.write_text("port: 8400\nvm_isolation: strict\nsandbox: strict\n", encoding="utf-8")
    assert migrate_server_config(path)                      # the ordinary one-line shape works
    assert read_yaml(path) == {"port": 8400, "sandbox": "strict"}


@pytest.mark.parametrize(("written", "address"), [
    ("desktop_view_url: http://172.30.7.20:6080/vnc.html", "http://172.30.7.21:6080/vnc.html"),
    ("desktop_view_url: 'http://10.1.2.3:6082/vnc.html'  # mine", "http://10.1.2.3:6082/vnc.html"),
    ("desktop_view_url: ''", ""),
    ("machine_view_url: http://10.1.2.3:1/vnc.html\ndesktop_view_url: http://172.30.7.20:6080/x",
     "http://10.1.2.3:1/vnc.html")])
def test_the_screens_address_moves_to_its_name_and_off_the_container_that_is_gone(
        tmp_path, written, address):
    """Only the address that container was pinned to is known to be wrong now."""
    path = tmp_path / "config.yaml"
    path.write_text(f"port: 8400\n{written}\n", encoding="utf-8")
    assert migrate_server_config(path)
    cfg, problems = load_server_config(path)
    assert cfg.machine_view_url == address
    assert not [p for p in problems if "unknown" in p]
    assert not migrate_server_config(path)


def test_the_retired_tokens_grant_goes_from_every_home_and_the_others_stay(make_routine, tmp_path):
    routine = make_routine(slug="holds-it")
    raw = read_yaml(routine / "routine.yaml", {})
    grants = {"secret:DESKTOP_VM_TOKEN": True, "secret:OTHER_KEY": False}
    atomic_write_yaml(routine / "routine.yaml", {**raw, "grants": grants,
                                                 "permissions": ["desktop-sessions"]})
    libgit.commit(routine, "granted", routines_home=None)
    chat = tmp_path / "conversations" / "chat"
    chat.mkdir(parents=True)
    atomic_write_yaml(chat / "routine.yaml", {"slug": "chat",
                                              "grants": {"secret:DESKTOP_VM_TOKEN": False}})
    (tmp_path / "conversations" / "broken" / "routine.yaml").mkdir(parents=True)

    homes = (routine.parent, chat.parent, tmp_path / "no-such-home")
    assert migrate_grants(*homes) == [f"{routine.parent.name}/holds-it", "conversations/chat"]
    cfg, _ = load_routine(routine)
    assert cfg.grants == {"secret:OTHER_KEY": False}
    # the permission stays, and nobody's commands move into the machine by a boot
    assert (cfg.permissions, cfg.isolation) == (["desktop-sessions"], "landlock")
    assert read_yaml(chat / "routine.yaml", {})["grants"] == {}
    assert libgit.git(routine, "status", "--porcelain", "routine.yaml").stdout == ""
    [row] = read_jsonl(changelog.path(routine.parent))
    assert (row["routine"], row["fields"]) == ("holds-it", ["grants"])
    assert migrate_grants(*homes) == []             # a second boot finds nothing


def _library(home, texts):
    for rel, text in texts.items():
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text, encoding="utf-8")
    libgit.git(home, "init", "-q")
    libgit.commit(home, "installed", routines_home=None)


def test_the_live_desktop_util_and_permission_take_the_released_text(tmp_path):
    """The seed sync only adds, so without this an instance keeps a util that asks for the token
    its own migration has just taken away.
    """
    home = tmp_path / "library"
    _library(home, {rel: f"old text\n{retired}\n" for _, rel, retired in SUPERSEDED})
    assert migrate_library(home, routines_home=tmp_path) == [rel for _, rel, _ in SUPERSEDED]
    for seed, rel, retired in SUPERSEDED:
        released = (repo_root() / seed).read_text(encoding="utf-8")
        assert retired not in released
        assert (home / rel).read_text(encoding="utf-8") == released
    assert libgit.git(home, "status", "--porcelain").stdout == ""
    assert migrate_library(home, routines_home=tmp_path) == []      # a second boot finds nothing


def test_a_library_document_of_the_owners_own_or_a_missing_one_is_left_alone(tmp_path):
    home = tmp_path / "library"
    _library(home, {"utils/desktop/main.py": "# mine, for another desktop\n"})
    assert migrate_library(home, routines_home=tmp_path) == []
    assert (home / "utils/desktop/main.py").read_text(encoding="utf-8") \
        == "# mine, for another desktop\n"
    assert not (home / "permissions").exists()
