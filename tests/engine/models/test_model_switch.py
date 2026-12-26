"""What a switch of model does to the prompt: it is re-fitted to the new window, and the turn's
retry debris is still dropped when that fitting rebuilt the message list."""

from __future__ import annotations

from types import SimpleNamespace

from chain_registry import VALID, ChainRegistry
from loop_endpoints import FakeEndpoint, fake_loop
from rsched.endpoints import failover
from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.models import serving
from rsched.engine.models.completion import next_action


def test_a_switched_to_model_gets_the_prompt_re_fit_to_its_window(monkeypatch):
    """A prompt fitted to the failed model may not fit the next one."""
    fitted = []
    monkeypatch.setattr(serving, "compact_if_needed",
                        lambda _loop, endpoint, ref: fitted.append((endpoint, ref.model)))
    monkeypatch.setattr(serving, "override_window", lambda _loop, ref: ref)

    loop = SimpleNamespace(ctx=SimpleNamespace(main_model=""))
    small = SimpleNamespace(endpoint="openrouter", model="glm-5.2-free", context_tokens=32_768)

    turn = serving.Serving([], "ep1", SimpleNamespace(endpoint="otari", model="big"))
    serving.adopt(loop, turn, ("ep2", small))

    assert (turn.endpoint, turn.ref) == ("ep2", small)
    assert fitted == [("ep2", "glm-5.2-free")], "the new model's window must re-fit the prompt"
    assert loop.ctx.main_model == "openrouter/glm-5.2-free"


def test_a_compaction_mid_turn_still_drops_the_turns_retry_debris(make_routine, monkeypatch):
    """A schema retry, then a hard failure: the fallback's smaller window makes the switch compact,
    which rebuilds the list. The debris is found by identity, so it does not ride the prompt for
    the rest of the run because the list got shorter than it was at the top of the turn."""
    malformed = Completion(text='{"kind": "util", "say": "no name"}', parsed=None,
                           usage={"in": 1, "out": 1})
    head = FakeEndpoint([malformed, EndpointError("head: HTTP 503 overloaded")])
    tail = FakeEndpoint([VALID])
    loop = fake_loop(make_routine, ChainRegistry(head, tail, name="debris-probe"))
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
    assert loop.messages == [kickoff, digest]
