# LLM endpoint setup

An **endpoint** is a model transport: one place the scheduler can send a chat completion to and get
an answer back from. A **model** is a named entry in the catalog that binds a provider's model id to
an endpoint. You configure both once, in Settings → LLM endpoints or in
`~/.config/routine-scheduler/config.yaml`, and every routine picks a model by its catalog name.

Four contracts hold for everything below:

- **An endpoint is a transport only.** The scheduler's engine is the one agent loop. A second agent
  loop in the path, such as a coding agent behind an API, is banned: it would work against the
  workflow and hide the conversation.
- **A limit belongs to the route and is discovered.** The same model can have another context window
  on another endpoint, so leave the figures blank.
- **A price is discovered too, or there is none.** Nothing is guessed.
- **Effort belongs to the job and not to the model**, so it is never on a catalog entry.

Three neighbours have their own guides: a routing gateway in front of the endpoints
([model gateway](model-gateway.md)), models that answer typed questions with probabilities
([decision models](decision-models.md)), and what calls cost ([run analytics](run-analytics.md)).

## The two kinds

| kind | what it talks to | credential |
|---|---|---|
| `openai` | any OpenAI-compatible chat API: OpenRouter, Featherless, Nano-GPT, vLLM, a gateway | an API key, or none for a local server |
| `anthropic` | the Anthropic Messages API, direct or through a compatible gateway or proxy | a provider key, or the gateway's own client key |

Most providers speak the `openai` dialect. Who pays for a call is decided by the account behind the
endpoint, not by its kind.

## Adding an endpoint (web UI)

1. **Add it.** Settings → LLM endpoints → *+ add endpoint*: a name, the kind and the base URL. The name
   is its identity and never changes.
2. **Give it a credential.** Put the key in Settings → Secrets and set the endpoint's `key_var` to that
   secret's name, or paste the key on the endpoint's card. A new endpoint may be saved before it has a
   key; if you name a `key_var` while adding it, that secret has to exist already.
3. **Test it.** Pick a model id on the card and press *test*. The result shows the latency, whether the
   reply kept a JSON schema, and the raw error when the call failed.
4. **Add its models.** *+ add model*: a catalog name, the endpoint, and the provider's model id.
5. **Point the roles at models.** Set the system model, and per routine the models its page offers.

### Roles

A routine names catalog models by role, in `models:`. An unset role falls back:

| role | used for | when unset |
|---|---|---|
| `main` | the routine's own turns, and its child runs by default | `system_model` |
| `tool_call` | model calls a util makes, a turn swapped down with `role_swap`, and the claim verifier | `system_tool_call_model`, else `system_model` |
| `uncensored` | taking over a refused turn | `system_uncensored_model`, else referral is off; `off` switches it off for one routine |
| `supervisor` | the overseer of the escalation ladder | the routine's `main` |

`uncensored` never falls back to the system model: handing a refusal to the model that everyone else
uses would only earn another one. `compaction_model` is an instance setting for archiving a long run's
context; blank uses the tool-call role, or `main` when that model's window is too small. A routine's
decision roles are described in [decision models](decision-models.md).

## Adding endpoints + models (config file)

```yaml
endpoints:
  OpenRouter:
    kind: openai
    base_url: https://openrouter.ai/api/v1
    key_var: OPENROUTER_API_KEY     # the name of a secret, never the key itself
models:
  glm:
    endpoint: OpenRouter
    model: z-ai/glm-5.2
  gpt-4o:
    endpoint: OpenRouter
    model: openai/gpt-4o
    multimodal: true                # this model sees images
system_model: glm
system_tool_call_model: ""          # blank: the system model
system_uncensored_model: ""         # blank: referral off
```

The loader never fails on a bad file. It loads what it can and reports every unknown key, invalid value
and dangling name as a problem.

### Endpoint fields (the transport)

| field | meaning |
|---|---|
| `kind` | `openai` or `anthropic` |
| `base_url` | everything before `/chat/completions`, or the root of a Messages API |
| `api_key`, `key_var`, `key_env_file` | where the credential is, see [Credentials](#credentials) |
| `schema_mode` | `openai` only, see below |
| `tool_choice` | `anthropic` only, see below |
| `context_tokens` | a window for models no provider figure exists for; default 25,000 |
| `temperature`, `max_tokens` | defaults a model inherits when it leaves them unset |
| `extra_body` | `openai` only: merged into every request body, for an aggregator's routing options |
| `gateway` | the `gateways:` entry this endpoint reaches models through, see [the route](#behind-a-gateway-the-route-decides) |

- **`schema_mode`** says how the endpoint enforces one JSON action per reply. `json_schema`, the default,
  sends a strict `response_format`. `none` asks for nothing, and the engine's validate-and-retry loop does
  the work. A provider that rejects `response_format` gets one retry without it, so the default is safe;
  `none` saves that round trip on a model that always rejects it.
- **`tool_choice`** says how the action tool is offered. `auto`, the default, lets the role's effort and the
  model's thinking reach the call. `forced` is for a route validated only that way, and it costs both. It is
  set in the config file only.

Everything else is on the endpoint's card, except `gateway`. A save that leaves `extra_body`,
`tool_choice` or `gateway` out keeps the stored value.

```yaml
extra_body:
  provider:
    ignore: [SomeProvider]          # OpenRouter: skip a backend that corrupts structured output
```

### Credentials

`endpoints/credentials.py` looks in three places, in this order:

1. `api_key` on the endpoint;
2. the secret named by `key_var`, in Settings → Secrets;
3. `key_var` inside the file named by `key_env_file`.

`key_var` defaults to `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` by kind. The card's credential line names the
place that is live, and warns when an inline key shadows a secret: then editing the secret changes nothing.
No route ever returns a key.

Over the API, `PUT /api/settings/endpoints/<name>` reads `api_key` in three ways: a value replaces the
stored key, blank or absent keeps it, and an explicit null removes it. A save that would leave a working
endpoint without any credential is refused. An endpoint that never had one, such as a local server, saves
normally.

### Model fields (the catalog)

| field | meaning |
|---|---|
| `endpoint`, `model` | the endpoint, and the provider's model id; both required |
| `multimodal` | whether it takes images and, on `anthropic`, PDFs; unset is on for `anthropic` and off for `openai` |
| `audio`, `video` | per-model opt-ins, off by default |
| `context_tokens` | the full input and output window; leave blank |
| `max_tokens` | the output asked for per completion; leave blank |
| `temperature` | leave blank on a model that rejects the parameter; the retry without it costs a round trip per turn |
| `fallbacks` | the ordered failover chain, see [below](#failover--cooldowns-fallbacks) |
| `note` | one line on when to use this model |

- **`multimodal`** is the master switch for native media. When it is off, images and PDFs go through the
  `vision` util instead. The `openai` kind carries no PDF, so there a PDF always takes that way.
- **`audio` and `video`** also need a wire that carries them. The `openai` kind carries audio and no video;
  the `anthropic` kind carries neither. Nothing stands in for them, so a file that cannot be sent is
  refused with the reason.
- **Size** is a second gate (`endpoints/media_types.py`): at most 7 MiB per file, and for an image at most
  2000 pixels per side, because a provider refuses the whole message for one image that is too large. A
  bigger image goes to the `vision` util, and the run is told the limit and the file's size. An image whose
  header cannot be read is judged by its bytes alone.
- **`context_tokens`** is compared with an estimate of the prompt. The run corrects the estimate from the
  prompt size the provider reports (`engine/prompt/window.py`).
- **`note`** is advice. `list_models` shows it to a run as `when_to_use`, and nothing in the engine decides
  anything by it (`tests/policy/test_model_note_is_advice.py`).

The Models panel marks a model whose output cap is still the engine's default, is implausibly low or
exceeds its window, and one whose hand-set window disagrees with the provider's figure.

### A listed model is not necessarily an enabled one

A subscription proxy lists the models it knows, which can include one the provider has not switched on for
the account. The *test* result therefore puts a plain-words hint above the raw error for three known cases
(`web/settings/endpoint_probe.py`): the provider answers not found, no signed-in account serves the id, or
every account that could serve it is unavailable. An error nobody has explained gets no hint.

### Model-id picker

The model id field is a list of what the endpoint itself says it serves
(`GET /api/settings/endpoints/{name}/model-ids`, answering `{ok, ids}` or `{ok: false, error}`). When the
endpoint cannot say, the field is a text box with the reason beside it. An id that is already configured
stays selectable and is marked *not listed*, so opening a card never changes the configuration.

A proxy lists nothing for an account it cannot use, so a signed-out login makes its models disappear from
the list.

### Effort (not a catalog attribute)

Reasoning effort is `low`, `medium`, `high`, `xhigh` or `max`; blank means the provider's default. It is
chosen where a model is used, so one catalog entry serves every level: per role on a routine
(`efforts: {role: level}`), per conversation, and beside each of the instance's own models
(`system_effort`, `system_tool_call_effort`, `system_uncensored_effort`, `compaction_effort`). The `openai`
kind sends `xhigh` and `max` as `high`.

Lower the effort when a reasoning model spends its whole output thinking and returns nothing.

## Failover & cooldowns (`fallbacks`)

A provider that is down is first retried inside the transport: up to three attempts, waiting as long as a
`Retry-After` says but at most 30 seconds. A refused connection is retried for up to two minutes, since a
restarting gateway comes back by itself and every fallback may sit behind the same port.

After that a model with `fallbacks: [other, …]` fails over. The turn is sent to the next model in the
chain, with that model's endpoint, temperature and output cap, and the role's one effort.

- **Chains are transitive and breadth-first** (`config.chain_names`): a model's own fallbacks first, then
  each of theirs, in the order written. A model that repeats, names itself or is not in the catalog is
  skipped and reported, and never cuts the chain short.
- **A failed model cools for five minutes**, or as long as its `Retry-After` when that is longer. Every
  later call in the same process skips it. A fresh run asks the first model again, which is how a recovered
  provider comes back.
- **A switch only moves forward within a run.** A cooldown lapses while a spent weekly quota does not, and
  each swing between two models writes the whole prompt cache again on both.
- **The one exception is the last resort.** When nothing usable is left ahead, the chain looks back once
  for a model whose cooldown has lapsed. It never goes back to one whose failure outlasts a cooldown: a
  spent quota, an account that cannot pay, a rejected key. The switch is marked `last_resort: true`.
- **An outage with nobody left to take the turn is waited out** (`engine/models/outage.py`). A gateway
  answers a 5xx of its own when it cannot reach the provider, so a lost route or a failed name lookup looks
  like a provider fault and would outlast the three attempts. When no member is usable, the serving model is
  asked again every ten seconds for up to five minutes, and only then does the run fail. A spent quota, an
  account that cannot pay and a rejected key are not waited for. The wait is one transcript `error` event
  with an `outage` payload, and an abort ends it.
- **The chain prefers a model that can take the request.** Images and prompt size travel with it, so a
  text-only or too-small model is passed over while a better one remains. This is a preference: when none
  fits, the next is taken, images become text through the `vision` util, and the prompt is compacted.
- **What failed is read from what the provider declared**, its error code and HTTP status, never from the
  sentences in the body (`endpoints/errorsignal.py`).

Each switch is a transcript `error` event with a `failover` payload, and a `model_failover` health event
([run analytics](run-analytics.md#a-cooling-primary-model-model_failover-model_chain_exhausted)). Each
turn's usage names the model that served it. When the whole chain is unusable the run fails and
`model_chain_exhausted` is filed.

```yaml
models:
  glm:
    endpoint: OpenRouter
    model: z-ai/glm-5.2
    fallbacks: [glm-featherless]
  glm-featherless:
    endpoint: Featherless
    model: zai-org/GLM-5.2
```

### A substituted run is told what it lost

Two notices with different lifetimes (`engine/models/substitution.py`):

- **Who is serving** steers the reply that follows, and is dropped once that reply is accepted.
- **A smaller window is announced durably**, as an engine note that names both models and both windows. The
  prompt states the window once, at boot, and an appended note is the only way to correct it. It appears
  when the window shrank against the model the run started with, once per new smallest window, and is kept
  across a resume.

### A prompt that is already too large

When the first prompt exceeds the window, the run starts all the same (`engine/prompt/floor.py`). The engine
drops the middle, trims what is still oversized, and says so in a note in the run's own prompt and in a
`prompt_floor_over_window` health event. The full conversation stays in the transcript. The run is not
refused, because the window is compared with an estimate. If it still does not fit, the event says
`fits: false` and the first call fails for length.

## Refusal takeover (the `uncensored` role) - with exponential back-off

When a model refuses a request, the `uncensored` model takes the whole turn over, with its context intact,
and its reply is the turn's action. It is an ordinary working model; the role exists so that every kind of
request can be processed. With no such model configured, a refusal is still detected and recorded.

**Detecting it** (`engine/models/refusal.py`):

- A provider's classifier stop is authoritative: `stop_reason` of `refusal` or `content_filter`, or a
  forwarded error whose message is the refusal.
- A reply in prose is a refusal at once when its opening sentence carries a known marker. A marker further
  in decides nothing, since an answer can mention what it could not do.
- Any other prose reply is screened by the decision model, which clears it when the probability of a refusal
  is under 0.3. Otherwise, or with no decision model, the `tool_call` model judges it.
- A reply that carries a JSON object is an answer and is not judged.

**Taking over** (`engine/models/serving.py`): the turn is sent to the uncensored model before the fallback
chain is tried, since the chain's other models would likely refuse the same content. If that model takes no
images, they are converted to text first. If it cannot serve either, the ordinary chain applies: the
refusing model is cooled and the next one asked, and without fallbacks the run fails and names the category.

**Backing off**: the takeover serves a window of turns that doubles with each consecutive refusal by the
regular model: 1, 2, 4, 8, then 16. The refused turn is the first of them. A turn the regular model
completes resets it. A refusal by the uncensored model is a dead end and never extends the window, so the
two never pass a refusal back and forth.

Each incident is a `refusal` transcript event. `referrals` in `status.json` and in the usage row counts the
requests the uncensored model served. A child run's turns are covered by the same loop; a model call that a
util makes is not, so such a call names the model it wants.

When the instance names no default, a new routine gets the role filled from what most existing routines
use, or from the catalog's one uncensored model (`authoring/uncensored_default.py`). In a conversation, a
person can also flag a reply as a refusal: see [conversations](conversations.md).

## Prompt caching (automatic — no config)

Cache traffic is reported apart from fresh input, as `cached_in` and `cache_write`, so a token budget keeps
its meaning. The engine only ever appends to the prompt, which is what lets a prefix hit.

- **The `anthropic` kind** sets explicit breakpoints on the tools, the system prompt and the last message
  of each turn.
- **OpenAI-style backends** cache a stable prefix by themselves and report the hit.
- **An `anthropic/…` model on OpenRouter** caches only on an explicit marker, so a conversation turn on one
  carries it.
- **A one-shot call** is not cached, since its prefix is never sent again. On the `anthropic` wire it carries
  one marker on a prefix too small to be written, because a proxy may add breakpoints of its own to a
  request that has none (`claim_placement` in `endpoints/wire/anthropic_messages.py`).

The provider's default lifetime of five minutes is kept, and there is no setting for it. A longer one costs
more per write on every turn, while only a turn that follows a long pause would gain.

## What each wire does with a reply

**`anthropic`** (`endpoints/wire/anthropic_api.py`). The action is one tool, offered on `auto`. A reply may
carry several calls, and actions in its text as well; the engine runs all of them in order
(`engine/actions/replyactions.py`). A reply that no action can be read from is asked for once more with the
tool forced. Past actions are sent back as calls of the tool, with their observations as the results. A
request rejected with a 400 is retried without the optional field at fault: the effort, the temperature, the
forced choice or the cache markers.

**`openai`** (`endpoints/wire/openai_compat.py`). The action is a strict `response_format`. A 400 that names
the format, and a 503 that may hide the same cause, are retried once without it. A 400 that names the
reasoning field or the cache markers is retried without those. A 402 that says how many
tokens the balance still affords is retried once at that ceiling, unless it is under 600 tokens, too few to
carry an action. A routine that keeps hitting this needs a lower `max_tokens` or a fuller account.

Both are plain `httpx` with `tenacity`, and no provider SDK: each of these retries needs the raw status and
body, and an SDK would add a second HTTP stack without removing one of them.

### Every retry attempt is visible

A retry is the same call, so it is recorded under the same id. `runs/<ts>/llm-tasks.jsonl` gets an `attempt`
record with `attempt`, `tries`, `after` (what ended the last one, naming the clock when it timed out) and
`retry_in`, and the console's activity dock shows the call as `retrying`. A model may take ten minutes over
one answer, so without this a retrying run would look frozen.

## Reaching a model the catalog does not carry

A child run's `model` is a role or a catalog name, and any other name is refused with the catalog listed.
A model outside the catalog is reached through a model-call util. `list_models` names the configured
endpoints with their kind and address, never a key.

A util that declares them receives what the engine knows (`endpoints/routine_env.py`):

| variable | content |
|---|---|
| `RSCHED_LLM` | every endpoint, the catalog, and what each role of this routine resolves to |
| `RSCHED_LLM_KEYS` | the keys of the endpoints those roles resolve to, and no others |
| `RSCHED_DECISIONS`, `RSCHED_DECISIONS_KEYS` | the same for decision models |

A util can therefore use the endpoint its routine runs on. That matters most for a routine whose files must
not leave the machine: give it a local endpoint, and its utils follow.

```yaml
endpoints:
  local:
    kind: openai
    base_url: http://192.0.2.10:8790/v1      # no key_var: this server wants none
```

## Provider recipes

- **OpenRouter**: `kind: openai`, `base_url: https://openrouter.ai/api/v1`. Ids look like `z-ai/glm-5.2`.
- **Featherless** serves public Hugging Face models at a flat rate: `kind: openai`,
  `base_url: https://api.featherless.ai/v1`. The id is the repository's, for example
  `huihui-ai/GLM-4-32B-0414-abliterated`.
- **Nano-GPT**: `kind: openai`, `base_url: https://nano-gpt.com/api/v1`. Use `schema_mode: none` for
  community models: their backends cannot follow a schema, and say so with a generic 503.
- **Your own vLLM**: `kind: openai`, `base_url: http://<host>:8000/v1`, and whatever key you gave it. This
  is the path for a model that no provider lists.
- **Anthropic**: `kind: anthropic` with no `base_url`. It is metered, so know your budgets.
- **A Claude or ChatGPT subscription**: `kind: anthropic` with the base URL and client key of the gateway
  that holds the login ([model gateway](model-gateway.md)).

A model with its guardrails removed is configured like any other. Such variants run mostly on community
backends, so expect `schema_mode: none`. When only the GGUF files exist, serve the model yourself.

The scheduler manages no subscription: signing in, renewing a login and reading what is left of its window
belong to the gateway. For OpenRouter and Nano-GPT the card shows the account's balance.

## Prices are DISCOVERED too — and never guessed

The daily refresh reads each configured model's price into `<routines>/.control/model-prices.json`
(`endpoints/catalog/prices.py`), so each completion carries a `notional` dollar figure. A model's route decides
the one source:

1. a bill the provider reports on the call itself;
2. for OpenRouter and Nano-GPT, the prices they publish for that exact id;
3. for any other route, the model's list price in the public reference catalog, under the name that vendors
   share.

A reported 0 is a subscription call's true bill and stays its `cost`; its notional figure is still the list
price. A model nobody prices is listed as `unpriced`, and its calls carry no figure. There is no price to
configure. A model that was never checked is priced at the next pass, not at the next daily refresh.

`budgets.max_cost` meters this figure. What that means per route is in
[run analytics](run-analytics.md#what-a-run-costs-volume-and-notional_cost).

## Windows and output caps are DISCOVERED — leave them blank

At boot and every 24 hours the daemon asks each provider for its models' limits and keeps the answers in
`<routines>/.control/model-limits.json` (`endpoints/catalog/limits.py`). A figure comes from the first of
these that has one:

```
the model's own value  →  what the provider reports  →  the endpoint's default  →  the engine's floor
```

The floor is a window of 25,000 tokens and an output cap of 16,384. A value on the model is you making it
smaller on purpose. The card says where each figure in force came from.

| endpoint | where the figures come from |
|---|---|
| behind a gateway | the catalog of the route the name resolves to |
| OpenRouter | its `/models`, by exact id |
| Nano-GPT | its detailed listing |
| Anthropic's own API | a built-in table of Claude windows; no output cap |
| any other | what its models listing carries; vLLM publishes a window |

Input and output share the window, so the engine subtracts the output cap from what the prompt may use. A
large cap makes a run compact earlier and never overflows. A model whose window leaves the prompt no room
is refused where it is chosen for a routine or a conversation.

Some catalogs publish an output maximum that is only a share of the window. Such a figure would leave the
prompt nothing, so it is replaced by the one the other catalogs agree on, or left unknown.

### Behind a gateway, the route decides

A gateway serves names of its own and routes each to a provider. The same model can have a smaller window on
a subscription than on the API, so its public figure is not used. Instead the endpoint names its gateway:

```yaml
gateways:
  otari:
    routes_file: /srv/llm-interfaces/config.yml     # the gateway's own routing file
    plans:                                          # which plan each subscription login holds
      cliproxy: [claude, antigravity]
      chatgpt: [codex-plus]
endpoints:
  otari:
    kind: anthropic
    base_url: http://172.17.0.1:4000/api
    gateway: otari
```

The routing file is read at each refresh (`endpoints/catalog/routes.py`), and a change to it takes effect at
the next pass. It is read as a file because the gateway's own interface for this needs its master key.

| the name's provider | catalog |
|---|---|
| one with `plans` | CLIProxyAPI's model catalog, for those plans; two plans that disagree leave it unknown |
| OpenRouter or Nano-GPT | that provider's listing, by exact id |
| Anthropic's own API | the built-in table |
| anything else | unknown |

The built-in table answers for Anthropic's own API alone, never for a proxy. A family it does not name stays
unknown.

### When a figure is missing

The card says which case it is, because only the first is a mistake:

- **The provider does not list the id**: a typo, or a model that is gone.
- **The provider lists the id without figures**: set the value by hand, or give the endpoint its `gateway`.
- **The provider publishes no listing, or is unreachable**: nothing can be said about the id.

## Troubleshooting

| symptom | cause and fix |
|---|---|
| the test reports an auth problem | the key is wrong or missing; see the card's credential line |
| the test says the schema was violated | the model cannot hold the JSON contract; use a stronger model |
| 503, though the provider lists the model | its backend cannot follow a schema; set `schema_mode: none` |
| empty or cut-off answers | the output went into reasoning; lower the role's effort |
| a run failed because the model refused the turn | give the model `fallbacks`, or the routine an `uncensored` model |
| dropped or foreign fields in replies | exclude that backend with `extra_body.provider.ignore` on OpenRouter |
