# Model gateway setup

A **gateway** is a service in front of the model providers. The scheduler sends it a model name, and the
gateway decides which provider serves that name and which key or subscription pays. This guide sets the
scheduler up with **Otari**, a routing gateway, and **CLIProxyAPI**, the proxy beside it that holds
subscription logins. Both run from a repository of their own,
[llm-interfaces](https://github.com/wehnsdaefflae/llm-interfaces); nothing in this repository starts them.

A gateway is optional. Without one, an endpoint talks to its provider directly ([endpoints](endpoints.md)). With
one, the division is strict:

| the scheduler | the gateway |
|---|---|
| the one agent loop; it sends completions over two wires | which provider serves a name |
| one client key per endpoint | provider keys and subscription logins |
| reads the routing file, to know each model's limits | owns the routing file |

## The endpoints

Each endpoint reaches the gateway at an address the scheduler's container can route to, here the docker host's
bridge address:

```yaml
gateways:
  otari:
    routes_file: /srv/llm-interfaces/config.yml
    plans:                       # which plan each subscription login holds
      cliproxy: [claude, antigravity]
      chatgpt: [codex-plus]
endpoints:
  otari:                         # the Messages wire
    kind: anthropic
    base_url: http://172.17.0.1:4000/api
    key_var: OTARI_API_KEY       # the name of a secret
    gateway: otari
  otari-openai:                  # the chat-completions wire
    kind: openai
    base_url: http://172.17.0.1:4000/api/v1
    key_var: OTARI_API_KEY
    gateway: otari
  otari-openai-plain:            # the same, for models that refuse response_format
    kind: openai
    base_url: http://172.17.0.1:4000/api/v1
    key_var: OTARI_API_KEY
    schema_mode: none
    gateway: otari
```

Store the gateway's client key in Settings → Secrets under that name. The `gateways:` block, and an endpoint's
`gateway`, are set in `config.yaml` by hand; the endpoint form keeps them.

- **`routes_file`** is the gateway's own routing file. The scheduler reads its `aliases:` and `providers:` at each
  limits refresh. The container needs a mount that reaches it.
- **`plans`** names the plan each login holds, because nothing on the wire says so and a model's window depends on
  it. When a plan changes, change it here.

With these two, every model is sized by the route its name takes and not by its public figure
([endpoints](endpoints.md#behind-a-gateway-the-route-decides)).

**A catalog entry names the model it wants**, by the gateway's own name for it, such as `claude-opus-5`. Moving a
model from a subscription to a paid key is then a change in the gateway, with no edit here. The model form lists
the names the gateway serves ([endpoints](endpoints.md#model-id-picker)). A listed name does not prove that its
route works, so *test* it first.

Reasoning effort is chosen per role and reaches every call
([endpoints](endpoints.md#effort-not-a-catalog-attribute)). A route that only works with the action tool forced
needs an endpoint with `tool_choice: forced`, and such a call is answered without thinking or effort.

**A fallback behind the same gateway does not help when the gateway is down.** A routine that must still run then,
such as one that maintains the gateway, needs a fallback model on an endpoint that goes to a provider or to the
proxy directly.

### When a provider refuses `response_format`

The `openai` adapter retries once without the field when the refusal names it, in the provider's words or in the
gateway's (`endpoints/wire/openai_compat.py`). For a model that refuses it every time, use the plain endpoint: the
retry costs a round trip per turn.

## What a call costs

The gateway can report what it billed for a call, as `cost_usd` in the usage block. Both chat adapters and the
decision adapter read it into the usage's `cost` (`reported_cost` in `endpoints/usage.py`), after a plain `cost` if
the provider sent one. A missing or malformed figure is no figure, never a zero.

- **A paid route**: the reported bill is the call's notional cost, so a cost budget is bounded by real spend.
- **A subscription route**: the reported 0 is its true bill and stays its `cost`. Its notional cost is the model's
  list price, which every ranking and cost budget reads
  ([run analytics](run-analytics.md#what-a-run-costs-volume-and-notional_cost)).

A gateway may serve one model on a subscription and as a paid route. The paid one is named with the suffix
`-metered`, for example `claude-opus-5-metered`. The scheduler drops that suffix when it looks up a list price
(`reference_name` in `endpoints/catalog/providers.py`). The window is still the paid route's own.

## Signing in, signing back in, and removing a login

Subscription logins belong to the proxy and are managed on its panel, at `/management.html`: which accounts are
signed in, signing one back in, removing one, and what is left of its window. The scheduler holds no management
key and shows none of this. When a login lapses, its calls fail and its models disappear from the model list.

If the panel sits behind a reverse proxy, two things need care: the panel's management API has to be routed there
along with the page, and the proxy may lock out an address after failed logins, which behind a reverse proxy is
everybody's address.

## Decisions through the gateway

A decision endpoint can use the gateway too, with the same key:

```yaml
decision_endpoints:
  otari-decisions:
    protocol: systemone
    base_url: http://172.17.0.1:4000/api/v1
    key_var: OTARI_API_KEY
decision_models:
  jev: {endpoint: otari-decisions, model: "openrouter:typesafe/jev-1.13"}
```

The wire is described in [decision models](decision-models.md#the-protocol).

## Verification

Use each endpoint card's *test* first. The opt-in suite then checks the whole contract against the gateway:
actions, history, images, usage and cache reads. These are real calls on your account. The suite reads the client
key from `CLIPROXY_API_KEY`, whichever service it belongs to:

```bash
CLIPROXY_API_KEY="$OTARI_API_KEY" RSCHED_LIVE_TESTS=1 \
  RSCHED_PROXY_URL=http://172.17.0.1:4000/api RSCHED_PROXY_MODEL=claude-sonnet-5 \
  uv run pytest -n0 -q tests/live/test_proxy_live.py::test_proxy_scheduler_contract
```

For a Codex model set `RSCHED_CODEX_MODEL` and select `-k "codex and anthropic"`.

The engine image also carries the `claude` command line, for the utils that run it with a login of their own.
Scheduler model calls never use it, so leave that login alone when you clean up endpoints.
