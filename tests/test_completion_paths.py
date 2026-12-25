"""Three edges of the completion cycle: re-fitting after a switch, who gets classified, and
what a turn leaves in the prompt.
"""

from types import SimpleNamespace

from chain_registry import VALID, _ChainRegistry
from loop_endpoints import _FakeEndpoint, _loop
from rsched.endpoints import failover
from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.models import serving
from rsched.engine.models.completion import next_action
from rsched.engine.models.refusal import is_prose


def test_a_switched_to_model_gets_the_prompt_re_fit_to_its_window(monkeypatch):
    fitted = []
    monkeypatch.setattr(serving, "compact_if_needed",
                        lambda _loop, endpoint, ref: fitted.append((endpoint, ref.model)))
    monkeypatch.setattr(serving, "_override_window", lambda _loop, ref: ref)

    loop = SimpleNamespace(ctx=SimpleNamespace(main_model=""))
    small = SimpleNamespace(endpoint="openrouter", model="glm-5.2-free", context_tokens=32_768)

    turn = serving.Serving([], "ep1", SimpleNamespace(endpoint="otari", model="big"))
    serving.adopt(loop, turn, ("ep2", small))

    assert (turn.endpoint, turn.ref) == ("ep2", small)
    assert fitted == [("ep2", "glm-5.2-free")], "the new model's window must re-fit the prompt"
    assert loop.ctx.main_model == "openrouter/glm-5.2-free"


def test_only_a_prose_reply_reaches_the_refusal_classifier():
    assert is_prose("I can't help with that. It would be unsafe.") is True
    assert is_prose("") is True
    # a JSON object that merely failed VALIDATION is a malformed action, not a decline
    assert is_prose('{"kind": "util", "say": "go"}') is False
    assert is_prose('Sure:\n```json\n{"kind": "finish"}\n```') is False


def test_a_compaction_mid_turn_still_drops_the_turns_retry_debris(make_routine, monkeypatch):
    """A schema retry, then a hard failure: the switch re-fits the prompt to the fallback's
    smaller window, and that compaction rebuilds the list. The turn's debris — the rejected
    reply, its correction, the failover notice — sat past the top-of-turn LENGTH the cleanup
    used to cut at, which the compacted list no longer reached, so all three rode along for
    the rest of the run and were re-read on every turn.
    """
    malformed = Completion(text='{"kind": "util", "say": "no name"}', parsed=None,
                           usage={"in": 1, "out": 1})
    head = _FakeEndpoint([malformed, EndpointError("head: HTTP 503 overloaded")])
    tail = _FakeEndpoint([VALID])
    loop = _loop(make_routine, _ChainRegistry(head, tail, name="debris-probe"))
    loop.messages += [{"role": "assistant" if i % 2 else "user", "content": f"turn {i}"}
                      for i in range(20)]
    kickoff = loop.messages[0]
    digest = {"role": "user", "content": "CONTEXT COMPACTED — the middle is archived"}

    def refit(lp, _endpoint, ref):
        # the fallback's window holds less: the middle goes, the newest three stay
        if ref.model == "tail-model":
            lp.messages = [lp.messages[0], digest, *lp.messages[-3:]]

    monkeypatch.setattr(serving, "compact_if_needed", refit)
    try:
        action, _usage = next_action(loop)
    finally:
        failover.reset()
    assert action is not None
    assert action["kind"] == "read_file"
    assert (head.calls, tail.calls) == (2, 1)
    assert loop.messages == [kickoff, digest], (
        "the turn's retry debris outlived the compaction that moved it: "
        + repr([m["content"][:60] for m in loop.messages[2:]]))
