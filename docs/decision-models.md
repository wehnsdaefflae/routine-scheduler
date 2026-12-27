# Decision models and the typed-question capability

A **decision model** answers a typed question with probabilities over the answers it was offered, and
never with text. Give it evidence and a question, and it returns the probability of yes, one probability per
option, or a weighted position on a scale. TypeSafe's **Jev** is one; a server that reads the same figures
out of an open model's logits, such as [local-model-server](https://github.com/wehnsdaefflae/local-model-server),
is another.

Most decisions a routine makes are small: route this, screen that, is this evidence enough. A chat model
answers with a sentence that has to be parsed back into a condition. A decision model gives the condition
itself, so there is no empty reply, no refusal in prose and no malformed JSON to handle.

It gives no reasons. Act on a probability with a threshold you can name, and ask a chat model when the
reason matters.

## The catalog

Decision models have a catalog of their own, in Settings → **Decision endpoints** or in `config.yaml`. The two
contracts are different, so no chat role can resolve to a decision model, and no typed question can reach a
chat model.

```yaml
decision_endpoints:
  openrouter-jev:
    protocol: systemone
    base_url: https://openrouter.ai/api/v1
    key_var: OPENROUTER_API_KEY       # the name of a secret; a chat endpoint may use the same one
  own-server:                         # a server of your own that reads images
    protocol: systemone
    base_url: http://192.0.2.10:8790/v1
    key_var: OWN_SERVER_TOKEN
    timeout_s: 600
decision_models:
  jev: {endpoint: openrouter-jev, model: typesafe/jev-1.13}
  vl8b: {endpoint: own-server, model: qwen3-vl-8b-instruct, multimodal: true}
decision_model: jev                   # the default for a question
decision_media_model: vl8b            # the default when the question carries images
```

| endpoint field | default |
|---|---|
| `protocol` | required; `systemone` is the only one |
| `base_url` | `https://api.typesafe.ai/v1` |
| `api_key`, `key_var`, `key_env_file` | the same three places as a chat endpoint's ([endpoints](endpoints.md#credentials)); `key_var` defaults to `TYPESAFE_API_KEY`. A key is required |
| `timeout_s` | 300, from 5 to 3600. A local model without a free GPU can take minutes over many photos |

A model's `multimodal` is off unless you set it. The protocol carries images, but its usual model, Jev, reads
none. The loader reports a model on an endpoint that does not exist, a default that names no decision model,
and an image default that takes no images (`config/decisions.py`). Each model card has a **test** button that
asks one yes/no question with an obvious answer.

**An instance without a decision model tells a run nothing about typed questions**: the capabilities line that
names the models is empty (`engine/prompt/capabilities.py`). Configuring the first one makes the capability
visible.

### Per routine

A routine or a conversation can name decision models of its own, in the same `models:` map as its chat models.
The pickers appear once the instance has a decision model.

```yaml
models: {main: opus, decision: jev, decision_media: vl8b}
```

A call that names no model takes the first configured one that can carry it (`default_decision_model` in
`endpoints/decisions.py`):

| the call carries | asked in this order |
|---|---|
| text only | the routine's `decision`, then the instance's `decision_model` |
| images | the routine's `decision_media`, then its `decision`, then the instance's `decision_media_model`, then `decision_model` |

A model that takes no images is passed over for an image call. The roles are checked where they are saved: a
chat model in a decision role, a decision model in a chat role, and a text-only model in `decision_media` are
refused (`settings/config_fields.py`). `rsched run-once --model decision=<name>` overrides one for a single
run.

## Asking one

A run reaches a decision model through a util, like every other thing outside itself. The util declares
`RSCHED_DECISIONS` and `RSCHED_DECISIONS_KEYS`, which carry the catalog and the keys of the endpoints this
routine's roles resolve to (`endpoints/routine_env.py`). `util name=list` shows the exact call form. There is no
action kind for it: a recipe that still names the retired one is told where the capability went
(`engine/actions/retiredkinds.py`).

A question has one of three types:

| type | offers | answers |
|---|---|---|
| yes/no | nothing | the probability of yes |
| choice | options, each with its meaning | the most probable option, and the probability of each |
| score | levels, lowest first | the probability-weighted level, 0 being the first |

Several questions over the same evidence go in one request, which reads the evidence once. Evidence is text or
a JSON document, and at most 16 images, judged together. Images for a text-only model are refused, and the
refusal names the models that take them. What a call spends is booked against the run.

Probabilities from a local model may be uncalibrated. Check them against known cases before you rely on a
threshold.

## The protocol

Every provider speaks one wire shape, and `endpoints/decisions.py` turns it into the engine's answers.

`POST {base_url}/systemone` carries:

| key | content |
|---|---|
| `model` | the provider's model id |
| `state` | the evidence, sent as text; a JSON document is announced as such |
| `questions` | a map from each question's name to its `type` (`noul` for yes/no, `choice` or `score`), `instructions` and `criteria` |
| `images` | optional: `data:` URLs |

| served by | `base_url` | model id |
|---|---|---|
| TypeSafe | `https://api.typesafe.ai/v1` | `jev-latest` |
| OpenRouter | `https://openrouter.ai/api/v1` | `typesafe/jev-1.13` |
| an Otari gateway | `{gateway}/api/v1` | `openrouter:typesafe/jev-1.13` |
| llama-server, local-model-server | the server's `/v1` | the model it loaded |

The request goes through the transport the chat endpoints use, so it has the same retries and shows in the
activity dock while it runs. A decision model is priced only by a bill its provider reports.

## What the engine itself asks

The engine puts three questions of its own to the routine's `decision` model:

- **Is this command risky?** While a run holds a machine whose login has root rights, the calls its
  `root_check` selects are rated before they run. A probability of 0.5 or more, or no answer, holds the call
  for the operator ([remote machines](remote-machines.md)).
- **Is this reply a refusal?** A prose reply is screened before a chat model judges it. A probability under 0.3
  clears it ([refusal takeover](endpoints.md#refusal-takeover-the-uncensored-role---with-exponential-back-off)).
- **Does the record support this claim?** A finish may skip the chat judge when every claim it marks as met
  scores at least 0.95, for a routine that [allows it](#the-claim-screen).

An absent answer never clears anything: the chat judge or the operator decides. The last two sites record both
models' answers in `.control/decision-shadow.jsonl` (`engine/models/screening.py`), so their thresholds can be
revised.

### The claim screen

`screen_claims: true` in `routine.yaml` says that a decision model may answer for the chat judge at this
routine's finishes. It is off by default and yours to set, under Models on the routine page: no pattern
carries it, and no `config_confirm` level lets a run change it. A change takes effect at the next run.

The setting allows the screen; the measurement admits it. A **pair** is a claim both models answered at a
finish, and it agrees when the probability, read at the stream's own threshold of 0.5, says what the judge
said. The engine reads the routine's newest 30 pairs from the stream at each finish it could skip
(`measures/decision_shadow.py`) and lets the screen answer only when at least 12 exist and all of them agree.
Too few pairs, a stream that cannot be read or no decision model leaves the judge in place.

A finish that skipped the judge adds no pair, because there is no verdict to compare. A single disagreement
stops the screen. The judge then runs at every finish and the pairs accumulate again, so the routine is
screened once more when its newest 30 pairs hold no disagreement.

The routine page shows the measurement beside the setting, and says when the setting is on but not in
effect. `GET /api/routines/{slug}/claim-screen` serves it: `agreed` of `compared` pairs, the `needed` minimum,
the `window`, whether the stream was `readable`, whether the measurement `admits` the routine, and the
`decision_model` that would answer.

## Hosting a model of your own

A decision model that reads images can run on a machine of your own. The server is a separate repository,
[local-model-server](https://github.com/wehnsdaefflae/local-model-server). It evaluates the prompt and reads the
probabilities of the declared answers from the logits, without generating text. How it loads models, shares the
GPU and batches images is documented there.

Configure it like any other decision endpoint: `protocol: systemone`, the server's `/v1` as `base_url`, the
token its installation wrote as a secret under `key_var`, and `multimodal: true` on the model. A hosted model is
the natural default for text, and a local one for images that must not leave the house.
