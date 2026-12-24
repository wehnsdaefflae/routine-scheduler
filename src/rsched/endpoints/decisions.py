"""Decision models: evidence and typed questions in, probabilities over the offered answers out
— never text, so there is no empty reply, prose refusal or malformed JSON to handle.

Holds the typed question/answer vocabulary, the one wire protocol (`systemone`), and how a call
finds its model. A transport, never a harness: one stateless request per call, retried only by
the shared loop, recorded and priced like a chat completion. Images are read and encoded at
send time and never stored; whether a model is sent any is its catalog `multimodal` flag.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from rsched.config import ServerConfig
from rsched.config.decisions import DecisionEndpointConfig, multimodal_effective

from .base import EndpointError
from .credentials import resolve_api_key
from .instrument import observe_call
from .media_types import read_media_b64
from .transport import json_or_raise, post_json, raise_for_status, with_retries
from .usage import reading as usage_reading

#: Where a protocol is served when `base_url` is blank — each vendor's own API root.
DEFAULT_BASE_URLS = {"systemone": "https://api.typesafe.ai/v1"}
#: Prefix announcing structured evidence as text (`evidence_text`).
EVIDENCE_HEADER = "EVIDENCE (JSON):\n"
#: The most images one `systemone` request may carry — the limit its servers enforce.
MAX_IMAGES = 16
#: A question type in the `systemone` wire's vocabulary.
_WIRE_TYPE = {"yes_no": "noul", "choice": "choice", "score": "score"}


@dataclass
class DecisionOption:
    """One answer a question offers: what the answer names it (`value`) and what it means."""

    value: str
    description: str = ""


@dataclass
class DecisionQuestion:
    """One typed question. `options` are the choices, or the score levels LOWEST FIRST; a
    yes/no question takes none.
    """

    name: str
    type: str
    question: str
    options: list[DecisionOption] = field(default_factory=list)


@dataclass
class DecisionImage:
    """An image the evidence includes, read and encoded only at send time."""

    path: Path
    media_type: str


@dataclass
class DecisionAnswer:
    """One question's typed answer, the same whatever protocol produced it.

    `probabilities` is keyed by the option VALUES that were sent (yes_no: "yes"/"no"), in the
    order sent. `probability` is P(yes) for a yes_no; `choice` the most probable value for a
    choice; `score` the probability-weighted level INDEX for a score, 0 being the first level.
    `confidence` is the provider's own figure where it reports one.
    """

    name: str
    type: str
    probabilities: dict[str, float] = field(default_factory=dict)
    probability: float | None = None
    choice: str | None = None
    score: float | None = None
    confidence: float | None = None
    refused: bool = False


@dataclass
class Decision:
    """A whole response: every question's answer, the usage, and who served it."""

    answers: list[DecisionAnswer]
    usage: dict = field(default_factory=lambda: {"in": 0, "out": 0})
    model: str = ""       # the snapshot that served the call, when the provider names it
    provider: str = ""


@dataclass
class DecisionRef:
    """A resolved catalog entry: what to call, where, and whether it may be sent images."""

    name: str
    endpoint: str
    model: str
    protocol: str
    multimodal: bool


class DecisionEndpoint(Protocol):
    """What a decision adapter implements: one stateless decision request."""

    name: str

    def decide(self, evidence: str | dict | list, images: list[DecisionImage],
               questions: list[DecisionQuestion], *, model: str, timeout: int) -> Decision:
        """Answer every question over the evidence (and images, where the protocol takes them)."""
        ...


# ---- the `systemone` wire -----------------------------------------------------------------

def _is_bare_json_document(text: str) -> bool:
    """Whether this text IS a JSON object or array and nothing else. A number, a quoted string
    or ordinary prose is not.
    """
    if text.lstrip()[:1] not in ("{", "["):
        return False
    try:
        return isinstance(json.loads(text), (dict, list))
    except ValueError:
        return False


def evidence_text(evidence: str | dict | list) -> str:
    """Evidence as the text a request carries. Structured evidence is serialised and ANNOUNCED
    (`EVIDENCE_HEADER`), and so is a caller's own string that is itself a bare JSON document: a
    gateway refuses a raw JSON object as evidence while answering the same content as text.
    """
    text = evidence if isinstance(evidence, str) else json.dumps(evidence, ensure_ascii=False,
                                                                 indent=1)
    return EVIDENCE_HEADER + text if _is_bare_json_document(text) else text


def wire_question(q: DecisionQuestion) -> dict:
    """One question in the wire's vocabulary. A choice's criteria map every option to its
    meaning (the option itself when none was given); a score's are the levels, lowest first.
    """
    out: dict = {"type": _WIRE_TYPE[q.type], "instructions": q.question}
    if q.type == "choice":
        out["criteria"] = {o.value: o.description or o.value for o in q.options}
    elif q.type == "score":
        out["criteria"] = [f"{o.value}: {o.description}" if o.description else o.value
                           for o in q.options]
    return out


def _answer(q: DecisionQuestion, raw: dict, name: str) -> DecisionAnswer:
    """One wire answer as a `DecisionAnswer`; a shape the question's type does not have raises."""
    try:
        if q.type == "yes_no":
            p = float(raw["noul"])
            return DecisionAnswer(q.name, q.type, {"yes": p, "no": round(1 - p, 6)},
                                  probability=p, confidence=max(p, 1 - p))
        rows = raw.get("probabilities") or {}
        conf = raw.get("confidence")
        confidence = float(conf) if isinstance(conf, (int, float)) else None
        if q.type == "choice":
            return DecisionAnswer(q.name, q.type, {str(k): float(v) for k, v in rows.items()},
                                  choice=str(raw["choice"]), confidence=confidence)
        probs = {q.options[int(k)].value: float(v) for k, v in rows.items()}
        return DecisionAnswer(q.name, q.type, probs, score=float(raw["score"]),
                              confidence=confidence)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise EndpointError(f"{name}: answer {q.name!r} does not have the {q.type} shape "
                            f"({exc!r}): {json.dumps(raw)[:300]}") from exc


# POST {base}/systemone
#   {"model": …, "state": <evidence text>, "images"?: [<data URL>, …],
#    "questions": {"<name>": {"type": "noul" | "choice" | "score", "instructions": …,
#                             "criteria": {"<option>": "<meaning>"} | ["<level>", …]}}}
#   → {"answers": {"<name>": {"noul": P(yes)}
#                            | {"choice", "confidence", "probabilities": {"<option>": p}}
#                            | {"score", "confidence", "probabilities": {"<index>": p}}},
#      "usage": {"input_tokens", "output_tokens", "cost"?, "cost_usd"?}}

class SystemOneDecisions:
    """The `systemone` protocol: one POST carrying the evidence and every question."""

    def __init__(self, cfg: DecisionEndpointConfig):
        self.name = cfg.name
        self.base_url = (cfg.base_url or DEFAULT_BASE_URLS["systemone"]).rstrip("/")
        self.cfg = cfg

    def resolve_key(self) -> str:
        """The key a request authenticates with. This wire requires one: a miss raises."""
        return resolve_api_key(name=self.name, api_key=self.cfg.api_key, key_var=self.cfg.key_var,
                               key_env_file=self.cfg.key_env_file, required=True)

    @staticmethod
    def body(evidence: str | dict | list, images: list[DecisionImage],
             questions: list[DecisionQuestion], model: str) -> dict:
        """The request body. A text-only call carries no `images` key at all, so no server sees
        an empty one.
        """
        out: dict = {"model": model, "state": evidence_text(evidence),
                     "questions": {q.name: wire_question(q) for q in questions}}
        if images:
            out["images"] = [f"data:{img.media_type};base64,{read_media_b64(img.path)}"
                             for img in images]
        return out

    def decide(self, evidence: str | dict | list, images: list[DecisionImage],
               questions: list[DecisionQuestion], *, model: str, timeout: int) -> Decision:
        """POST the questions; answers come back under the names they were asked by."""
        if len(images) > MAX_IMAGES:
            raise EndpointError(f"{self.name}: the systemone protocol takes at most "
                                f"{MAX_IMAGES} images per request — {len(images)} were given")
        body = self.body(evidence, images, questions, model)
        headers = {"Authorization": f"Bearer {self.resolve_key()}"}

        def call() -> dict:
            resp = post_json(f"{self.base_url}/systemone", body, headers, timeout,
                             name=self.name)
            raise_for_status(resp, self.name)
            return json_or_raise(resp, self.name)

        data = with_retries(call)
        raw = data.get("answers")
        answers: dict = raw if isinstance(raw, dict) else {}
        missing = [q.name for q in questions if not isinstance(answers.get(q.name), dict)]
        if missing:
            raise EndpointError(f"{self.name}: no answer came back for {', '.join(missing)}: "
                                f"{json.dumps(data)[:300]}")
        usage_raw = data.get("usage") or {}
        # this protocol reports no cache traffic
        usage = usage_reading(usage_raw,
                              fresh_in=int(usage_raw.get("input_tokens") or 0),
                              out=int(usage_raw.get("output_tokens") or 0))
        return Decision([_answer(q, answers[q.name], self.name) for q in questions], usage,
                        model=str(data.get("model") or ""),
                        provider=str(data.get("provider") or ""))


_ADAPTERS: dict[str, type[SystemOneDecisions]] = {"systemone": SystemOneDecisions}


# ---- which model a call goes to -----------------------------------------------------------

def make_decision_endpoint(cfg: DecisionEndpointConfig) -> DecisionEndpoint:
    """The adapter for one configured decision endpoint, by its protocol."""
    if cfg.protocol not in _ADAPTERS:
        raise EndpointError(f"{cfg.name}: unknown decision protocol {cfg.protocol!r}")
    return _ADAPTERS[cfg.protocol](cfg)


def resolve_decision(server: ServerConfig, name: str) -> tuple[DecisionEndpoint, DecisionRef]:
    """A decision-catalog NAME as its adapter and resolved ref."""
    mc = server.decision_models.get(name)
    if mc is None:
        raise EndpointError(f"decision model {name!r} is not configured")
    ep = server.decision_endpoints.get(mc.endpoint)
    if ep is None:
        raise EndpointError(f"decision model {name!r}: its endpoint {mc.endpoint!r} is not "
                            "configured")
    ref = DecisionRef(name=name, endpoint=ep.name, model=mc.model, protocol=ep.protocol,
                      multimodal=multimodal_effective(mc, ep))
    return make_decision_endpoint(ep), ref


def _takes_images(server: ServerConfig, name: str) -> bool:
    try:
        return resolve_decision(server, name)[1].multimodal
    except EndpointError:
        return False


def default_decision_model(server: ServerConfig, roles: dict | None, *, images: bool) -> str:
    """The model a call that names none goes to, or "" when none is configured.

    The routine's own roles come before the instance defaults, and the first configured model
    that can CARRY the call wins: a text call asks the routine's `decision`, then the instance
    `decision_model`; a call with images asks the routine's `decision_media`, then its
    `decision` if that one takes images, then the instance `decision_media_model`, then
    `decision_model`. A text-only choice is passed over for an image call rather than refused.
    """
    roles = roles or {}
    if not images:
        candidates = [roles.get("decision"), server.decision_model]
    else:
        candidates = [roles.get("decision_media"), roles.get("decision"),
                      server.decision_media_model, server.decision_model]
    named = [c for c in candidates if c]
    for name in named:
        if not images or _takes_images(server, name):
            return name
    return named[0] if named else ""


def pick_decision_model(server: ServerConfig, name: str | None, *, images: bool,
                        roles: dict | None = None) -> tuple[DecisionEndpoint, DecisionRef]:
    """The model a call goes to: the one it names, else `default_decision_model` for its payload
    under the routine's `roles` (its `models:` map).

    Raises a TEACHING `EndpointError`, every alternative named, when the choice cannot carry the
    call: a name not in the catalog, no default configured, or images for a text-only model.
    """
    catalog = server.decision_models
    if name:
        if name not in catalog:
            raise EndpointError(f"{name!r} is not a decision model. Decision models: "
                                f"{', '.join(sorted(catalog)) or 'none configured'}")
        chosen = name
    else:
        chosen = default_decision_model(server, roles, images=images)
        if not chosen:
            raise EndpointError("no decision model is set for this call — name one with "
                                "`model`, or have the user set this routine's decision role "
                                "(routine page → Models) or the instance default (Settings → "
                                f"Decision endpoints): {', '.join(sorted(catalog)) or 'none'}")
    endpoint, ref = resolve_decision(server, chosen)
    if images and not ref.multimodal:
        takes = [n for n in sorted(catalog) if _takes_images(server, n)]
        raise EndpointError(f"decision model {chosen!r} takes text only, and this call carries "
                            f"images. Models that take images: {', '.join(takes) or 'none'} — "
                            "name one with `model`, or decide on a text description instead")
    return endpoint, ref


def decision_catalog(server: ServerConfig, roles: dict | None = None) -> list[dict]:
    """Every decision model as one row — what a run is shown. The `default` marks are what a
    call naming no model gets under these routine `roles`.
    """
    text_default = default_decision_model(server, roles, images=False)
    image_default = default_decision_model(server, roles, images=True)
    rows: list[dict] = []
    for name in sorted(server.decision_models):
        try:
            _, ref = resolve_decision(server, name)
        except EndpointError as exc:
            rows.append({"name": name, "error": str(exc)})
            continue
        defaults = [label for label, chosen in (("default", text_default),
                                                ("default for images", image_default))
                    if chosen == name]
        rows.append({"name": name, "endpoint": ref.endpoint, "model": ref.model,
                     "protocol": ref.protocol, "images": ref.multimodal,
                     **({"default": " · ".join(defaults)} if defaults else {})})
    return rows


def decide(endpoint: DecisionEndpoint, ref: DecisionRef, evidence: str | dict | list,
           images: list[DecisionImage], questions: list[DecisionQuestion], *, timeout: int,
           purpose: str) -> Decision:
    """One decision request, recorded like a chat completion while it is in flight."""
    return observe_call(lambda: endpoint.decide(evidence, images, questions, model=ref.model,
                                                timeout=timeout),
                        endpoint=ref.endpoint, model=ref.model, purpose=purpose, kind="decide")
