"""The engine's own model subcalls go through ONE route, so silence cannot be accepted by omission (goal b6, F921). Each site used to hand-assemble the same ref-derived keywords and decide for itself what an EMPTY reply meant: four raised, five read nothing as an answer. Under test is the route (`endpoints/subcall`), the keywords it forwards off the resolved ModelRef, the named failure silence now raises, and the opt-out a caller that WANTS an empty reply has to write down."""

from __future__ import annotations

from pathlib import Path

import pytest

from ctx_builders import make_ctx
from rsched.config import ModelRef
from rsched.endpoints.base import Completion, EndpointError
from rsched.endpoints.subcall import EmptyReplyError, subcall

REPO = Path(__file__).resolve().parents[1]


class _Recorder:
    """An endpoint that records the kwargs it was called with and returns a scripted reply."""

    name = "scripted"

    def __init__(self, reply: Completion | BaseException | None = None):
        self.reply = reply if reply is not None else Completion(text="an answer")
        self.calls: list[dict] = []

    def complete(self, messages, **kw):
        self.calls.append(kw)
        if isinstance(self.reply, BaseException):
            raise self.reply
        return self.reply


def _ref(**over) -> ModelRef:
    base = {"endpoint": "scripted", "model": "m", "effort": "high", "temperature": 0.25,
            "max_tokens": 4096, "name": "scripted/m"}
    return ModelRef(**{**base, **over})


def test_the_route_forwards_the_resolved_models_own_options():
    """The whole reason the route exists: a caller cannot drop `effort` or `temperature` by
    forgetting the keyword, because it never writes them — they come off the ModelRef the
    registry resolved."""
    ep = _Recorder()
    subcall(ep, _ref(), [{"role": "user", "content": "hi"}], purpose="p", kind="k")
    sent = ep.calls[0]
    assert sent["model"] == "m"
    assert sent["effort"] == "high"
    assert sent["temperature"] == 0.25
    assert sent["max_tokens"] == 4096
    assert sent["purpose"] == "p" and sent["kind"] == "k"


def test_a_caller_may_budget_its_own_output_cap():
    """A decompose sizes one stage's reply below the model's cap, so the override is the one
    ref-derived option a caller may replace — and only when it passes a figure."""
    ep = _Recorder()
    subcall(ep, _ref(), [], purpose="p", kind="k", max_tokens=512)
    assert ep.calls[0]["max_tokens"] == 512


def test_silence_raises_a_named_failure_rather_than_returning_nothing():
    """A `Completion` holding nothing is indistinguishable from an answer to a caller that
    parses it — the error names the model, the purpose and the stop reason instead."""
    ep = _Recorder(Completion(text="  \n ", stop_reason="stop"))
    with pytest.raises(EmptyReplyError) as caught:
        subcall(ep, _ref(), [], purpose="refusal · classify reply", kind="llm_action")
    message = str(caught.value)
    assert "EMPTY completion" in message
    assert "scripted/m" in message
    assert "refusal · classify reply" in message
    assert "stop_reason=stop" in message


def test_the_named_failure_is_an_endpoint_error_of_the_engines_empty_class():
    """Every converted caller already handles `EndpointError` the way it should handle
    silence, and the health stream already has a class for it — so silence joins the
    vocabulary the engine uses for a silent turn instead of inventing a second one."""
    ep = _Recorder(Completion(text=""))
    with pytest.raises(EndpointError) as caught:
        subcall(ep, _ref(), [], purpose="p", kind="k")
    exc = caught.value
    assert isinstance(exc, EmptyReplyError)
    assert exc.retryable is False, "no reworded prompt fixes a model that said nothing"
    assert exc.signal is not None and exc.signal.engine == "empty"


def test_a_reply_whose_later_object_arrived_is_an_answer():
    """The route consults the one shared predicate, so a reply chaining calls — nothing in
    `parsed`, an object in `parsed_rest` — is not silence."""
    comp = Completion(text="", parsed=None, parsed_rest=[{"kind": "finish"}])
    assert subcall(_Recorder(comp), _ref(), [], purpose="p", kind="k") is comp


def test_a_caller_that_wants_an_empty_reply_says_so():
    """Opting out is explicit and local: the caller measuring a transport gets the empty
    Completion back, and no other caller inherits that."""
    comp = Completion(text="")
    out = subcall(_Recorder(comp), _ref(), [], purpose="p", kind="k", allow_empty=True)
    assert out is comp and out.is_empty()


def test_a_transport_failure_passes_through_untouched():
    """The route adds no retry and no failover: those are policies its callers differ on, and
    swallowing a transport error here would make one site's recovery another's surprise."""
    boom = EndpointError("429 from the pool", retryable=True)
    with pytest.raises(EndpointError) as caught:
        subcall(_Recorder(boom), _ref(), [], purpose="p", kind="k")
    assert caught.value is boom


def test_the_distiller_names_silence_instead_of_failing_on_empty_json(monkeypatch):
    """Before the route, a silent system model reached `json.loads("")` and the operator's
    save-as-playbook button reported a JSON decode error about a reply that did not exist.
    Silence is non-retryable, so the chain is NOT walked — a model that said nothing has not
    failed as a transport."""
    from rsched.library.playbooks import playbook_distill

    ep = _Recorder(Completion(text=""))

    class _Registry:
        def __init__(self, server):
            pass

        def for_system(self):
            return ep, _ref()

        def resolve_chain(self, name, effort=None):
            raise AssertionError("silence must not walk the fallback chain")

    import rsched.endpoints as endpoints_pkg
    monkeypatch.setattr(endpoints_pkg, "EndpointRegistry", _Registry)

    class _Server:
        system_model = "Primary"
        system_effort = "high"

    with pytest.raises(EmptyReplyError) as caught:
        playbook_distill._infer(_Server(), "prompt", purpose="Distil", kind="save-playbook")
    assert "EMPTY completion" in str(caught.value)
    assert len(ep.calls) == 1, "a silent model must not be asked again"


def test_the_refusal_classifier_fails_open_on_a_silent_model(tmp_path):
    """A classifier that said nothing has not found a refusal, and the same fail-open answer this path already gives a dead endpoint is the right one — what changes is that silence reaches the handler at all instead of being parsed as "no refusal", and that a reply which never came is not booked as one (F1063: the context is real, so `usage` is the engine's own fold rather than a stand-in's raising stub)."""
    from rsched.engine.models import refusal

    ep = _Recorder(Completion(text=""))

    class _Registry:
        def for_model(self, role, models, efforts):
            return ep, _ref()

    ctx = make_ctx(tmp_path, registry=_Registry())
    # Text that no marker confirms, so the classification path is the one under test.
    assert refusal.is_refusal(ctx, "Here is the analysis you asked for.") is False
    assert len(ep.calls) == 1
    assert ctx.usage == {"in": 0, "out": 0}, "a reply that never came must not be booked as one"


def test_no_engine_subcall_site_can_accept_silence_by_omission():
    """The structural claim. Every module that buys a completion for the ENGINE either goes
    through the route (which decides silence for it) or consults the predicate itself; a new
    site added with neither is exactly how F921 happened five times over."""
    sites = ["engine/models/refusal.py", "engine/finish/verifier.py", "engine/loop/historyarchive.py",
             "engine/models/completion.py", "authoring/pipeline.py", "authoring/suggest.py",
             "authoring/generate.py", "library/playbooks/playbook_distill.py",
             "runs/conversations.py"]
    undecided = []
    for site in sites:
        src = (REPO / "src" / "rsched" / site).read_text(encoding="utf-8")
        if "is_empty()" not in src and "subcall(" not in src:
            undecided.append(site)
    assert not undecided, f"these buy a completion without deciding what silence means: {undecided}"
