# Decision models and the typed-question capability

A **decision model** answers a typed question with **probabilities over the answers it was
offered** — never text. Give it some evidence and a question; it returns P(yes) for a yes/no
question, one probability per option for a choice, or a probability-weighted position on an
ordered scale for a score. TypeSafe calls the family *System One* and its model **Jev**;
SemIf/OpenJev reads the same answer out of an
open model's logits, and that is what [local-model-server](https://github.com/wehnsdaefflae/local-model-server)
runs on predator.

Most decisions a routine makes are small — route this, screen that, is this evidence enough. A
chat model answers them by writing a sentence the run then parses back into an `if`. A decision
model *is* the `if`: there is no reply text, so there is no empty completion that looks like
agreement, no refusal hidden in prose and no malformed JSON — the failure modes a free-text
model call has to defend against. It is also fast and cheap: one reading of the evidence
answers every question asked of it, and output tokens are free or nonexistent.

## The catalog

Decision models have their own catalog beside the LLM one, in Settings → **Decision endpoints**
(or `config.yaml`). It is separate on purpose: no chat role can resolve into a decision model, and a typed
question can never be handed a chat model — the two contracts are different.

```yaml
decision_endpoints:
  predator:            # local-model-server on the GPU box
    protocol: systemone
    base_url: http://192.168.0.246:8790/v1
    key_var: PREDATOR_DECISIONS_TOKEN
    timeout_s: 600     # a dozen photos on a CPU fallback takes minutes
  openrouter-jev:
    protocol: systemone
    base_url: https://openrouter.ai/api/v1
    key_var: OPENROUTER_API_KEY      # the same key the LLM endpoint uses
  otari-decisions:                   # the same Jev through an Otari gateway (docs/model-gateway.md)
    protocol: systemone
    base_url: http://172.17.0.1:4000/api/v1
    key_var: OTARI_API_KEY
decision_models:
  vl8b: {endpoint: predator, model: qwen3-vl-8b-instruct, multimodal: true}
  jev: {endpoint: openrouter-jev, model: typesafe/jev-1.13}
decision_model: jev            # what a decide call uses when it names none
decision_media_model: vl8b     # …and when it carries images (blank → decision_model)
```

A decision model's `multimodal` defaults to its protocol's (`DECISION_MEDIA_DEFAULT`): off for
`systemone`. The protocol CARRIES images; the default only says what its usual model reads — Jev
reads none — so a vision model served on it (through a gateway, llama-server or
local-model-server) is switched on by its own `multimodal: true`. The
loader reports a model bound to a missing endpoint, a default that is not in the catalog, and an
image default that does not take images (`config/decisions.py`). Each model card has a **test** button: one yes/no question with
an obvious answer, showing latency, P(yes) and usage.

**An instance with no decision model tells a run nothing about typed questions** — the
CAPABILITIES line naming them is empty when the catalog is (`engine/prompt/decisioncatalog.py`), so
configuring the first model is what makes the capability visible. Until D288 this was a KIND
projected out of the schema; since the capability travels by util, what is withheld is the
knowledge of which models answer, which is the thing a run needs to name one.

### Per routine

A routine (or a conversation) can pick its own decision models, the way it picks its chat ones:
the routine page's **Models** group carries two more roles once the instance has a decision
model — `decision` (typed questions) and `decision_media` (those that carry images,
offering only the models that take them). A conversation's header carries the picker.
They live in the same `models:` map in routine.yaml:

```yaml
models: {main: Opus medium, decision: predator-vl8b, decision_media: predator-vl8b}
```

A call that names no `model` takes the first configured model that can carry it — the routine's
roles before the instance defaults (`endpoints/decisions.default_decision_model`):

| call carries | asked in order |
|---|---|
| text only | the routine's `decision` → the instance `decision_model` |
| images | the routine's `decision_media` → its `decision` if that takes images → the instance `decision_media_model` → `decision_model` |

A text-only choice is passed over for an image call rather than refused, so a routine that picked
Jev for its text still has its photos judged. The roles are checked where they are saved: a chat
model in a decision role, a decision model in a chat role, and a text-only model in
`decision_media` are all refused (`settings/config_fields.validate_models`). `rsched run-once --model
decision=<name>` overrides one for a single run. CAPABILITIES marks the defaults THIS routine
gets, so a run reads its own picture.

### The engine's own question: root commands

The engine asks the same model one question of its own: while a run holds a machine whose login
has root rights, *would this call risk serious harm?* — the call and the five before it as
evidence (the routine's `root_check` picks which calls: `remote` commands, `any` tool call, or
`off`), the routine's `decision` role (else the instance default) answering, the spend folded
into the run like any typed question. P(risky) ≥ 0.5, or no answer at all, holds the call for the
operator (docs/remote-machines.md § Root command check).

### The engine's own questions: refusals and finish claims (D287)

Two classifications the engine used to put to a chat model go to the decision model FIRST.
**A refusal**: a prose reply no decline marker confirmed is screened (`refusal · classify
reply`); P(refusal) under `refusal.FLAG_THRESHOLD` (0.3) clears it, and only a reply at or above
it — or any reply, when no decision model answers — reaches the `tool_call` chat judge
(`refusal · judge reply`). **A finish's claims**: for the routines `engine/finish/claim_screen.py`
names, a finish whose every claim scores ≥ 0.95 skips the prose verifier. Both sites keep
writing `.control/decision-shadow.jsonl` — each model's answer wherever both spoke, and
`judge_skipped: true` where the screen's answer stood — so the bars stay revisable.

## The protocol

Every provider speaks one wire shape; its adapter (`endpoints/decisions_systemone.py`)
normalises it to the engine's answers. OpenAI's Decisions API (`POST {base}/decisions`) had an
adapter of its own until it was removed: no configured endpoint used it.

| protocol | request | carries | served by |
|---|---|---|---|
| `systemone` | `POST {base}/systemone` — `state` (string, object or array), a `questions` MAP (`noul` / `choice` with `criteria` map / `score` with `criteria` levels) and an optional `images` list of `data:image/…;base64,…` URLs (at most 16) | text; **images** where the server reads them | TypeSafe direct (`https://api.typesafe.ai/v1`, `jev-latest`, a TypeSafe key) · OpenRouter (`https://openrouter.ai/api/v1`, `typesafe/jev-1.13` or `~typesafe/jev-latest`, an OpenRouter key) · an Otari gateway (`{gateway}/api/v1`, its key, e.g. `openrouter:typesafe/jev-1.13`) · llama-server and local-model-server, which read the images |

OpenRouter's `/api/alpha/decisions` takes the same Jev shape as `/api/v1/systemone`; the adapter
uses the latter, which is the same path on both vendors. The adapter goes through the shared
transport helpers — retries on 408/409/429/5xx, the credential ladder (inline key → Secrets →
env file), auth failures flagged for the UI — and every call is recorded like a chat completion,
so it shows in the LLM activity dock while it runs. Usage folds into the run's budget; `cost` is
booked when the provider reports it (OpenRouter as `cost`, an Otari gateway as `cost_usd`).

## Asking one

Until D288 (2026-11-25) this was an action kind of its own, `decide`. The operator's ruling was
to *convert fully*: reaching a model — free-text or typed — is a util capability, so the engine
keeps one way of buying inference instead of two. The GRAMMAR below is unchanged, because it is
the decision wire's, not the action's; what changed is that a run spells it as a util call and
reads the util's own usage for the exact flags. A retired kind is refused with a correction
naming the capability (`engine/renamedkinds.RETIRED`), so a recipe still saying `decide` is
told where to go rather than merely refused.

- a question + options asks a **choice**; each option is `value: what it means` and the answer
  names the value. No options asks **yes/no** (the answer is P(yes)). A **score** reads the
  options as ordered levels, **lowest first**, and answers with the probability-weighted
  level index. 2–26 options.
- a BATCH asks **several independent questions over the same evidence in one call** — each
  with its own snake_case name, question, answer type and options. One reading of the
  evidence answers all of them; on predator the encoded images are kept in the cache across them,
  so six questions over five photos cost about one.
- the EVIDENCE is text or a JSON object/array, and up to 16 files may be attached: images
  (png/jpeg/webp/gif, ≤ 7 MiB each) go to a model that takes them and are judged **together**;
  text files are read in whole as named evidence fields, so a long document is classified without
  passing through the run's own context first. At most 120,000 characters of text per call.
- naming a MODEL picks one from the catalog; without it the call goes to the routine's own
  decision role, else the instance default for its payload (see *Per routine* above). Images
  bound for a text-only model are refused, naming the models that take them.
- `background: true` defers the call like any other util call, and its spend still books
  against the run (`engine/actions/utilspend.py`).

The observation is numbers only:

```
OBSERVATION (decide · vl8b over 2 images):
- full_body: P(yes) = 0.962
- mood: bright, confidence 0.70 — calm 0.300 · bright 0.700
- build: score 1.99 on 0..2, confidence 0.99 — [0] slight 0.000 · [1] average 0.010 · [2] strong 0.990
```

A decision model gives no reasons. Act on the probability with a threshold you can name, and
ask a chat model when the reason matters. Probabilities from a quantised local model are uncalibrated unless
a temperature was fitted for the workload — the 9B's measured calibration was good, the 4B's was
not (below).

## predator: hosting the measured model

The model measured in conversation `c-20261002-165425` — **Qwen3-VL-8B-Instruct Q4_K_M + its
mmproj (Q8_0)**, read the SemIf way: the prompt is evaluated and the logits at the last position
are softmaxed over only the declared answer letters, nothing generated — is served by its own
repository, [local-model-server](https://github.com/wehnsdaefflae/local-model-server). It runs on
`ubuntu-predator` as the systemd user unit `local-model-server.service` on port 8790, installed by
that repository's `install.sh`, and serves `/v1/systemone` as well as OpenAI's `/v1/decisions`
shape and `/v1/chat/completions`. Until 0.483.0 its code lived here as
`deploy/decision-server/`; how it loads, unloads, shares the GPU with training jobs and batches
images is documented — and tested — there now.

Configure it like any other decision endpoint: `protocol: systemone` with `multimodal: true` on
the model (that protocol's default is off), `base_url: http://192.168.0.246:8790/v1`, and the
bearer token the server's install wrote, stored in Secrets under the endpoint's `key_var`.

Measured on predator, 2026-10-07 (RTX 3060 laptop, 6 GB): 12/12 correct on the ground-truth
shapes (shape, colour, three-sides, edges), ~2.2 s for four questions over one small image,
~6 s per 512-px photo (the CPU vision encode dominates). Earlier measurements on SemIf's committed
144-row authored fixture (mean family balanced accuracy): this VL-8B **0.8795** on text, the
text-only Qwen3.5-9B **0.9317**, hosted Jev **0.883** (TypeSafe's subset). So for text-only
decisions Jev (on OpenRouter, or through the gateway) is the natural default and predator's model
the image one.
