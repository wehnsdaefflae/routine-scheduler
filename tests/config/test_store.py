"""config.yaml's one runtime writer: no save loses another's edit, and none mirrors or creates more
than it names."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from rsched.config import ServerConfig, load_server_config
from rsched.config.store import ConfigFileMissingError, reload_into, rewrite_block, update_config
from run_builders import hammer


def test_concurrent_saves_never_lose_an_edit(tmp_path):
    """Every settings handler is sync, so two saves run on two worker threads at once: each reads
    config.yaml, changes its own key and writes the whole file, and without the lock the later
    write undoes the earlier save."""
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({"token": "t"}), encoding="utf-8")
    server = SimpleNamespace(source=cfg)

    def save(tag: int) -> None:
        for i in range(25):
            update_config(server, lambda raw, k=f"k{tag}_{i}": raw.update({k: 1}))

    assert hammer(save) == []
    saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert len(saved) == 1 + 6 * 25 and saved["token"] == "t"


def test_a_save_mirrors_only_the_fields_it_names(tmp_path):
    """The live ServerConfig takes the named fields from the file and nothing else: a save of
    one block must not move an install-time field a hand edit changed underneath the daemon."""
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({"port": 9000}), encoding="utf-8")
    server, _ = load_server_config(cfg)
    cfg.write_text(yaml.safe_dump({"port": 9001, "max_concurrent_runs": 5}), encoding="utf-8")
    assert reload_into(server, cfg, "max_concurrent_runs") == []
    assert (server.port, server.max_concurrent_runs) == (9000, 5)


def test_a_block_rewrite_starts_from_empty_and_returns_the_loaders_problems(tmp_path):
    """`rewrite_block` hands the mutator an empty block when the key is absent, writes it back
    under that key, mirrors the named field and returns what the loader said about the file."""
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({"token": "t"}), encoding="utf-8")
    server, _ = load_server_config(cfg)
    problems = rewrite_block(
        server, "models", lambda block: block.update(m={"endpoint": "nope", "model": "x"}),
        "models")
    assert yaml.safe_load(cfg.read_text(encoding="utf-8"))["models"] == {
        "m": {"endpoint": "nope", "model": "x"}}
    assert set(server.models) == {"m"}
    assert problems == ["models.m: endpoint 'nope' is not configured"]


def test_a_save_with_no_file_to_rewrite_is_refused(tmp_path):
    """A config that names no file, or whose file is gone, has nothing to rewrite — the save
    raises rather than creating a file the daemon was never started on."""
    for server in (ServerConfig(), ServerConfig(source=tmp_path / "gone.yaml")):
        with pytest.raises(ConfigFileMissingError, match="server config file not found"):
            update_config(server, lambda raw: raw.update(port=1))
    assert not (tmp_path / "gone.yaml").exists()


def test_the_api_answers_a_missing_config_file_with_a_500_that_says_so(api_client):
    """The settings routes keep their answer for a config file deleted under the daemon: a
    500 whose detail names the cause, not a bare internal error."""
    c, _ = api_client
    c.app.state.server.source.unlink()
    r = c.put("/api/settings/system-model", json={"name": "m", "effort": ""})
    assert r.status_code == 500
    assert r.json() == {"detail": "server config file not found"}
