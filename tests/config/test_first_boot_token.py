"""A fresh deploy never serves an open API: the first boot writes tokens of its own, not the published
placeholders of the example config."""

import yaml

from rsched.config import first_boot


def test_the_first_boot_writes_tokens_that_are_nobodys_placeholder(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    monkeypatch.setattr(first_boot, "config_file", lambda: config)
    assert first_boot.ensure_config() is True
    published = yaml.safe_load(first_boot._example_config().read_text(encoding="utf-8"))
    written = yaml.safe_load(config.read_text(encoding="utf-8"))
    for key in first_boot.TOKEN_KEYS:
        assert len(written[key]) >= 24 and written[key] != published.get(key), key
    assert first_boot.ensure_config() is False
    assert yaml.safe_load(config.read_text(encoding="utf-8")) == written
