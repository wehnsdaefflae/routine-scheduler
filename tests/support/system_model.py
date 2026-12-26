"""A scripted SYSTEM model: what the scheduler itself asks for outside any run (a pattern draft, a
description, a structured answer) is served from a queue of replies.
"""

from __future__ import annotations

import json

import pytest

from rsched.config import ModelRef
from rsched.endpoints.base import Completion


class SystemModel:
    """One queued reply per `complete()`: a str is the reply's text, a dict its parsed object (when a
    schema was asked for), an exception is raised. `calls` holds what each call was given."""

    def __init__(self, replies: list) -> None:
        self.replies = list(replies)
        self.calls: list[dict] = []

    def complete(self, messages, **kw) -> Completion:
        self.calls.append({"messages": messages, **kw})
        if not self.replies:
            raise AssertionError("scripted system model ran out of replies")
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        usage = {"in": 7, "out": 3}
        if isinstance(item, dict):
            return Completion(text=json.dumps(item), usage=usage,
                              parsed=item if kw.get("schema") else None)
        return Completion(text=str(item), usage=usage)


def system_model(monkeypatch: pytest.MonkeyPatch, module: str, replies: list) -> SystemModel:
    """Serve `replies` to whatever `module` asks the system model for."""
    model = SystemModel(replies)

    class Registry:
        def __init__(self, _server) -> None: ...

        def for_system(self):
            return model, ModelRef(endpoint="scripted", model="sys", name="system")

    monkeypatch.setattr(f"{module}.EndpointRegistry", Registry)
    return model
