"""The title and tags a conversation gives itself after its first message."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from rsched.endpoints.base import Completion
from rsched.runs import conversations as conv_mod
from servers import seeded_server


@pytest.fixture
def server(tmp_path):
    """Tmp homes over a copy of the real library seed."""
    return seeded_server(tmp_path)


def test_autolabel_fallback_never_raises(server):
    d = conv_mod.create_conversation(server, slug="c-label", first_message="hello world")
    conv_mod.autolabel(server, d, "hello world")   # dummy endpoint is unreachable → no-op
    raw = yaml.safe_load((d / "routine.yaml").read_text())
    assert raw["name"] == "hello world"


def test_autolabel_rewrites_config_atomically(server, monkeypatch):
    """The label is written off the reply path while the daemon may scan the file, so it lands
    whole, keeps every other key and leaves no temp file."""
    d = conv_mod.create_conversation(server, slug="c-atomic", first_message="track my garden beds")
    before = yaml.safe_load((d / "routine.yaml").read_text())

    class FakeEndpoint:
        def complete(self, *a, **k):
            # a real Completion: a namespace would be missing whatever field production reads next
            return Completion(parsed={"title": "Garden bed tracker",
                                      "tags": ["Garden", "WEEKLY!"]}, text="")

    class FakeRegistry:
        def __init__(self, _server): ...
        def for_model(self, kind, models, efforts):
            return FakeEndpoint(), SimpleNamespace(model="m", effort=None, temperature=None, max_tokens=None)

    monkeypatch.setattr("rsched.endpoints.EndpointRegistry", FakeRegistry)
    conv_mod.autolabel(server, d, "track my garden beds")
    raw = yaml.safe_load((d / "routine.yaml").read_text())   # parses whole → no torn write
    assert raw["name"] == raw["description"] == "Garden bed tracker"
    assert raw["tags"] == ["garden", "weekly"]               # normalized lowercase slugs
    untouched = {k: v for k, v in before.items() if k not in ("name", "description", "tags")}
    assert {k: raw[k] for k in untouched} == untouched       # the rest of the config survives
    assert not list(d.glob("*.tmp"))                         # tmp file was renamed, not left


def test_autolabel_uses_the_conversations_own_model(server, monkeypatch):
    """The system model might refuse the request a conversation pinned to another model was
    opened for."""
    d = conv_mod.create_conversation(server, slug="c-mdl", first_message="hello",
                                     models={"main": "uncensored-x"})
    seen: dict = {}

    class FakeEndpoint:
        def complete(self, *a, **k):
            return Completion(parsed={"title": "Titled thing", "tags": []}, text="")

    class FakeRegistry:
        def __init__(self, _server): ...
        def for_model(self, kind, models, efforts):
            seen["kind"], seen["models"] = kind, dict(models)
            return FakeEndpoint(), SimpleNamespace(model="m", effort=None, temperature=None, max_tokens=None)
        def for_system(self):
            raise AssertionError("autolabel must resolve the conversation's model, not the system one")

    monkeypatch.setattr("rsched.endpoints.EndpointRegistry", FakeRegistry)
    conv_mod.autolabel(server, d, "hello")
    assert seen["kind"] == "main"
    assert seen["models"] == {"main": "uncensored-x"}
    assert yaml.safe_load((d / "routine.yaml").read_text())["name"] == "Titled thing"
