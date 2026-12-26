"""An endpoint's credit balance: which providers have one, and where it is read."""
from types import SimpleNamespace

from rsched.web.settings.endpoint_credits import (
    CREDIT_MANAGE_URLS,
    credits_provider,
    nanogpt_balance_url,
)


def ep(kind="openai", base_url=""):
    return SimpleNamespace(kind=kind, base_url=base_url)


def test_provider_sniff():
    assert credits_provider(ep(base_url="https://openrouter.ai/api/v1")) == "openrouter"
    assert credits_provider(ep(base_url="https://nano-gpt.com/api/v1")) == "nanogpt"
    assert credits_provider(ep(base_url="https://api.example.com/v1")) is None
    assert credits_provider(ep(kind="anthropic", base_url="https://nano-gpt.com/api/v1")) is None
    assert credits_provider(ep(base_url=None)) is None


def test_every_provider_has_a_manage_link():
    assert set(CREDIT_MANAGE_URLS) == {"openrouter", "nanogpt"}
    assert all(u.startswith("https://") for u in CREDIT_MANAGE_URLS.values())


def test_nanogpt_balance_url_lives_on_the_origin():
    # the configured base is the OpenAI-compatible /api/v1 — check-balance is NOT under it
    assert nanogpt_balance_url("https://nano-gpt.com/api/v1") \
        == "https://nano-gpt.com/api/check-balance"
    assert nanogpt_balance_url("https://nano-gpt.com/api/v1/") \
        == "https://nano-gpt.com/api/check-balance"


def test_a_balance_answer_off_the_documented_shape_reads_as_an_error(api_client, monkeypatch):
    """A 200 whose body is not the documented JSON is provider trouble, which the card shows as
    text."""
    import httpx

    from rsched.config import EndpointConfig

    c, _ = api_client
    c.app.state.server.endpoints["or"] = EndpointConfig(
        kind="openai", base_url="https://openrouter.ai/api/v1", api_key="sk-test")
    for body in ("<html>checking your browser</html>", '{"data": [1, 2]}', "[]",
                 '{"data": {"total_credits": "lots"}}'):
        monkeypatch.setattr(httpx, "get", lambda *_a, _body=body, **_k: httpx.Response(
            200, text=_body))
        r = c.get("/api/settings/endpoints/or/credits")
        assert r.status_code == 200, (body, r.text)
        assert r.json()["ok"] is False and r.json()["manage_url"] == CREDIT_MANAGE_URLS["openrouter"]
        assert r.json()["error"]
