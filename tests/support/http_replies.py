"""An HTTP answer for the endpoint tests: what a provider would send back over `httpx.post`."""

from __future__ import annotations

import json


class FakeResponse:
    """The parts of an `httpx.Response` an adapter reads: status, JSON body, text and headers."""

    def __init__(self, status_code=200, payload=None, text="", headers=None):
        self.status_code = status_code
        self._payload = payload
        self.text = text or (json.dumps(payload) if payload else "")
        self.headers = headers or {}

    def json(self):
        return self._payload


class BrokenJSONResponse(FakeResponse):
    """A 200 whose body is not JSON (truncated stream, proxy garbage)."""

    def json(self):
        raise json.JSONDecodeError("Expecting value", self.text, 0)


def answering(bodies: list, *payloads: dict):
    """A `httpx.post` answering `payloads` in order, recording every body it was sent."""
    it = iter(payloads)

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        return FakeResponse(payload=next(it))
    return fake_post


#: A conversation of every role an adapter renders.
MESSAGES = [
    {"role": "system", "content": "be brief"},
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": "hello"},
    {"role": "user", "content": "continue"},
]
