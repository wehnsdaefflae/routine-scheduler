"""A structured answer from the system model is held to its schema whichever way it arrives, with one retry
and a named reason when it stays malformed."""

from rsched.config import ServerConfig
from rsched.endpoints.askjson import ask_json
from system_model import system_model

_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["slug", "confidence"],
           "properties": {"slug": {"type": "string"}, "confidence": {"type": "number"}}}


def test_a_malformed_reply_is_asked_again_with_what_was_wrong(monkeypatch):
    ep = system_model(monkeypatch, "rsched.endpoints.askjson", ["not json at all", {"slug": "general-task", "confidence": 0.8}])
    obj, why = ask_json(ServerConfig(), "pick one", _SCHEMA, purpose="test")
    assert obj == {"slug": "general-task", "confidence": 0.8} and why == ""
    assert len(ep.calls) == 2
    retry_msgs = ep.calls[1]["messages"]
    assert retry_msgs[-1]["content"].startswith("Invalid:")
    assert retry_msgs[-2]["role"] == "assistant"


def test_a_natively_parsed_reply_is_held_to_the_schema_too(monkeypatch):
    """A provider's native schema mode hands back a parsed object without enforcing the schema. A
    reply missing a required field costs one retry, and the retry's history holds no empty turn."""
    ep = system_model(monkeypatch, "rsched.endpoints.askjson", [{"slug": "general-task"}, {"slug": "general-task", "confidence": 0.7}])
    obj, _why = ask_json(ServerConfig(), "pick one", _SCHEMA, purpose="test")
    assert obj == {"slug": "general-task", "confidence": 0.7}
    assert len(ep.calls) == 2
    retry = ep.calls[1]["messages"]
    assert retry[-2]["role"] == "assistant" and retry[-2]["content"]
    assert retry[-1]["content"].startswith("Invalid:")


def test_replies_that_stay_malformed_are_named_so(monkeypatch):
    system_model(monkeypatch, "rsched.endpoints.askjson", ["nope", "still nope"])
    assert ask_json(ServerConfig(), "pick one", _SCHEMA, purpose="test") == (None, "malformed")
