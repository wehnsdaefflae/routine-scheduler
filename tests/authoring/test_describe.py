"""A routine's generated description is told the task and its sibling routines, and falls back to the name
rather than stopping the creation that asked for it."""

import pytest

from rsched.authoring.describe import generate_description
from rsched.config import ServerConfig
from system_model import system_model


@pytest.fixture
def server(tmp_path) -> ServerConfig:
    server = ServerConfig()
    server.routines_home = tmp_path / "routines"
    server.routines_home.mkdir()
    return server


def test_the_description_is_the_models_and_the_prompt_carries_the_task(server, monkeypatch):
    ep = system_model(monkeypatch, "rsched.endpoints.askjson", [{"description": "Polls the arxiv grammar feed each run and publishes a "
                        "deduped digest; needs the websearch util; writes digest.html."}])
    out = generate_description(
        server, name="Arxiv Digest",
        instruction="Watch the arxiv grammar feed and publish a digest")
    assert out.startswith("Polls the arxiv grammar feed")
    prompt = ep.calls[0]["messages"][0]["content"]
    assert "PURPOSE" in prompt and "DEPENDENCIES WITH OTHER ROUTINES" in prompt
    assert "Watch the arxiv grammar feed" in prompt


def test_without_an_endpoint_the_description_is_the_name(server, monkeypatch):
    system_model(monkeypatch, "rsched.endpoints.askjson", [RuntimeError("no endpoint")])
    assert generate_description(server, name="Fallback Name",
                                        instruction="do a thing") == "Fallback Name"


def test_an_empty_task_never_calls_the_model(server, monkeypatch):
    ep = system_model(monkeypatch, "rsched.endpoints.askjson", [])
    assert generate_description(server, name="Just A Name", instruction="  ") == "Just A Name"
    assert ep.calls == []


def test_a_sibling_whose_routine_yaml_is_no_mapping_is_left_out(server, monkeypatch):
    for slug, text in (("listy", "- a\n- b\n"), ("named", "name: Named one\ntags: [x]\n")):
        (server.routines_home / slug).mkdir()
        (server.routines_home / slug / "routine.yaml").write_text(text, encoding="utf-8")
    ep = system_model(monkeypatch, "rsched.endpoints.askjson", [{"description": "It watches things."}])
    assert generate_description(server, name="N", instruction="watch") == (
        "It watches things.")
    prompt = ep.calls[0]["messages"][0]["content"]
    assert "- named: Named one [x]" in prompt and "listy" not in prompt


def test_a_sibling_whose_tags_are_no_list_costs_its_tags_not_the_description(server, monkeypatch):
    for slug, tags in (("numbered", "5"), ("worded", "news")):
        (server.routines_home / slug).mkdir()
        (server.routines_home / slug / "routine.yaml").write_text(
            f"name: {slug}\ntags: {tags}\n", encoding="utf-8")
    ep = system_model(monkeypatch, "rsched.endpoints.askjson", [{"description": "It watches things."}])
    assert generate_description(server, name="N", instruction="watch") == (
        "It watches things.")
    prompt = ep.calls[0]["messages"][0]["content"]
    assert "- numbered: numbered\n- worded: worded\n" in prompt
