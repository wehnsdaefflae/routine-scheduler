"""`config/config.example.yaml` against the `ServerConfig` it documents: the file a first boot
writes an instance's config from names every key the loader reads, and every key it shows —
set or commented out — is the default the loader would use anyway."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from rsched.config.server import ServerConfig, load_server_config

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "config.example.yaml"
#: `source` is the loader's own stamp, never a key of the file; `source_repo` is described in
#: prose only, because its default is the checkout the daemon runs from, never a fixed path.
PROSE_ONLY = frozenset({"source", "source_repo"})
#: The two tokens are placeholders a first boot replaces, never defaults.
PLACEHOLDERS = frozenset({"token", "routine_token"})


def _commented_out(text: str) -> dict:
    """The keys the example shows commented out, parsed as the YAML they would be."""
    lines = [m.group(1) for m in re.finditer(r"(?m)^# ([a-z_]+: .*)$", text)]
    doc = yaml.safe_load("\n".join(lines))
    return doc if isinstance(doc, dict) else {}


def test_the_example_names_every_key_the_loader_reads():
    """A key the example leaves out is one an operator finds only by reading the source."""
    text = EXAMPLE.read_text(encoding="utf-8")
    shown = set(yaml.safe_load(text)) | set(_commented_out(text))
    missing = sorted(set(ServerConfig.model_fields) - PROSE_ONLY - shown)
    assert not missing, f"config.example.yaml never names {missing}"
    assert "source_repo" in text
    unknown = sorted(shown - set(ServerConfig.model_fields))
    assert not unknown, f"config.example.yaml names {unknown}, which the loader does not read"


def test_the_example_loads_clean_and_shows_only_defaults(tmp_path):
    """The example says a commented-out key takes the value beside it, so each one — and each
    key it sets — has to be the loader's default; a first boot must change nothing but tokens."""
    text = EXAMPLE.read_text(encoding="utf-8")
    cfg, problems = load_server_config(EXAMPLE)
    assert problems == []
    defaults = ServerConfig().model_dump(mode="json")
    loaded = cfg.model_dump(mode="json")
    differs = sorted(k for k in yaml.safe_load(text) if k not in PLACEHOLDERS
                     and loaded[k] != defaults[k])
    assert not differs, f"the example sets {differs} to something other than the default"

    probe = tmp_path / "config.yaml"
    probe.write_text(yaml.safe_dump(_commented_out(text)), encoding="utf-8")
    uncommented, problems = load_server_config(probe)
    assert problems == []
    shown = uncommented.model_dump(mode="json")
    differs = sorted(k for k in _commented_out(text) if shown[k] != defaults[k])
    assert not differs, f"the example shows a non-default value beside {differs}"
