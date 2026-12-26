"""Which member of a fallback chain serves next: a failed one cools, the chain moves forward only, and it
reaches back to a recovered member solely when the alternative is an exhausted chain, never to one whose
failure outlasts its cooldown.
"""

from __future__ import annotations

import time

import pytest

from rsched.config import ModelRef
from rsched.endpoints import InstrumentedEndpoint, failover
from rsched.endpoints.base import EndpointError
from rsched.endpoints.errorsignal import ErrorSignal
from scripted_endpoint import ScriptedEndpoint

#: every chain member takes anything — the capability filter is exercised on its own below
ANY_REQUEST = {"has_media": False, "prompt_tokens": 0}


def test_cooldown_mark_clear_expiry():
    assert not failover.is_cooling("ep", "m")
    failover.mark_failed("ep", "m")
    assert failover.is_cooling("ep", "m")
    failover.clear("ep", "m")
    assert not failover.is_cooling("ep", "m")
    failover.mark_failed("ep", "m", cooldown_s=0.01)
    assert failover.is_cooling("ep", "m")
    time.sleep(0.03)
    assert not failover.is_cooling("ep", "m")   # expired marks self-clean


def test_a_provider_that_asked_for_longer_is_cooled_for_longer():
    """`Retry-After` is the provider STATING when it will serve again, and the default is a guess:
    probing before the stated time is a sure failure, and a shorter hint never shortens the
    default."""
    assert failover.cooldown_for(EndpointError("boom")) == failover.COOLDOWN_S
    assert failover.cooldown_for(
        EndpointError("429", retryable=True, retry_after=30)) == failover.COOLDOWN_S
    assert failover.cooldown_for(
        EndpointError("429", retryable=True, retry_after=3600)) == 3600

    # and the instrumentation seam — the one place a transport failure is cooled — uses it
    inner = ScriptedEndpoint([
        EndpointError("rate limited", retryable=True, retry_after=0.05)])
    inner.name = "epQ"
    with pytest.raises(EndpointError):
        InstrumentedEndpoint(inner).complete([{"role": "user", "content": "x"}], model="m-q")
    assert failover.is_cooling("epQ", "m-q")
    time.sleep(0.07)                      # the hint was shorter than the default…
    assert failover.is_cooling("epQ", "m-q")   # …so the default still governs


def test_instrumented_endpoint_marks_provider_health_failures():
    # a retryable-class failure (outage/rate limit — the adapter's retries exhausted) cools
    ep = InstrumentedEndpoint(ScriptedEndpoint([EndpointError("overloaded", retryable=True)]))
    with pytest.raises(EndpointError):
        ep.complete([{"role": "user", "content": "hi"}], model="test-model")
    assert failover.is_cooling("scripted", "test-model")
    # a DETERMINISTIC failure (bad key / malformed request — a config error) must NOT cool:
    # a Settings probe with a wrong credential would otherwise poison resolution for 5 min
    ep2 = InstrumentedEndpoint(ScriptedEndpoint([EndpointError("bad key", auth=True)]))
    with pytest.raises(EndpointError):
        ep2.complete([{"role": "user", "content": "hi"}], model="cfg-model")
    assert not failover.is_cooling("scripted", "cfg-model")
    # a NON-EndpointError (a bug, not a provider failure) must not mark a cooldown
    ep3 = InstrumentedEndpoint(ScriptedEndpoint([ValueError("bug")]))
    with pytest.raises(ValueError, match="bug"):
        ep3.complete([{"role": "user", "content": "hi"}], model="other-model")
    assert not failover.is_cooling("scripted", "other-model")


def _ref(name, endpoint="ep", model=None, **attrs):
    return object(), ModelRef(endpoint=endpoint, model=model or f"id-{name}", name=name,
                              **attrs)


def test_pick_and_next_after():
    chain = [_ref("a"), _ref("b"), _ref("c")]
    assert failover.pick(chain) is chain[0]
    failover.mark_failed("ep", "id-a")
    assert failover.pick(chain) is chain[1]
    failover.mark_failed("ep", "id-b")
    failover.mark_failed("ep", "id-c")
    assert failover.pick(chain) is chain[0]   # all cooling → the head, never a stall
    # next_after walks forward, skipping cooling members; back only as a LAST RESORT
    failover.reset()
    failover.mark_failed("ep", "id-b")
    assert failover.next_after(chain, chain[0][1], **ANY_REQUEST) is chain[2]
    assert failover.next_after(chain, chain[2][1], **ANY_REQUEST) is chain[0]  # a recovered a
    assert failover.next_after(chain, _ref("ghost")[1], **ANY_REQUEST) is None  # unknown ref


def test_pick_never_walks_back_up_a_chain_it_has_left():
    """A cooldown expires; a weekly quota does not. Once the engine has ABANDONED a member, `pick`
    starts from the one now serving however often it is asked, so an exhausted primary cannot
    flap back in and take a cold cache write on both models with it."""
    chain = [_ref("a"), _ref("b"), _ref("c")]
    assert failover.pick(chain) is chain[0]
    # the primary fails hard mid-turn and the chain advances
    failover.mark_failed("ep", "id-a", cooldown_s=0.01)
    assert failover.next_after(chain, chain[0][1], **ANY_REQUEST) is chain[1]
    time.sleep(0.03)                                    # the cooldown lapses…
    assert not failover.is_cooling("ep", "id-a")
    for _ in range(3):
        assert failover.pick(chain) is chain[1]         # …and the run stays where it is
    # a fresh process (a fresh run) probes the head again — that is what lifts an outage
    failover.reset()
    assert failover.pick(chain) is chain[0]


def test_the_serving_mark_names_a_member_not_a_provider_model():
    """One provider model can sit in a chain twice, under two catalog names that differ only in
    effort. A mark naming it by (endpoint, model) would read back as the FIRST such member, the
    head the run abandoned, on exactly the chains built to step down in effort."""
    chain = [_ref("opus-high", model="opus"), _ref("sonnet", model="sonnet"),
             _ref("opus-low", model="opus")]
    failover.mark_failed("ep", "opus", cooldown_s=0.01)
    assert failover.next_after(chain, chain[0][1], **ANY_REQUEST) is chain[1]
    time.sleep(0.03)                                    # opus's cooldown lapses…
    failover.mark_failed("ep", "sonnet")
    assert failover.next_after(chain, chain[1][1], **ANY_REQUEST) is chain[2]
    assert failover.pick(chain) is chain[2]             # …and the run stays on opus-low


def test_only_a_deliberate_abandonment_moves_the_serving_mark():
    """`pick` READS the mark and never writes it, and that is the whole safety of the
    scheme: the mark is keyed by chain HEAD and several roles resolve one head (a routine's
    `main` and its `llm` role on the same model). A write from `pick` would let one
    transient 5xx on a cheap subcall demote the MAIN turn loop for the rest of the run."""
    chain = [_ref("a"), _ref("b"), _ref("c")]
    failover.mark_failed("ep", "id-a", cooldown_s=0.01)
    assert failover.pick(chain) is chain[1]             # a subcall steps around the outage
    time.sleep(0.03)
    assert failover.pick(chain) is chain[0]             # …and the head is picked up again


def test_next_after_prefers_a_member_that_can_take_this_request():
    """Images and prompt size travel WITH the request, so a rung that cannot hold them is
    passed over while a capable one remains: trying it costs a round trip AND marks a
    healthy model cooling for five minutes. A preference, never a veto — when nothing fits,
    the next member is still taken so the engine can repair the request."""
    chain = [_ref("head", multimodal=True, context_tokens=200_000),
             _ref("text-only", multimodal=False, context_tokens=200_000),
             _ref("small", multimodal=True, context_tokens=32_768),
             _ref("roomy", multimodal=True, context_tokens=200_000)]
    # an image turn skips the text-only rung
    assert failover.next_after(chain, chain[0][1],
                               has_media=True, prompt_tokens=0) is chain[2]
    failover.reset()
    # a 165k prompt skips the 32k rung (its own output cap is reserved first)
    assert failover.next_after(chain, chain[1][1],
                               has_media=False, prompt_tokens=165_078) is chain[3]
    failover.reset()
    # nothing after `small` fits → the first usable one is taken anyway, never "exhausted"
    assert failover.next_after(chain[:3], chain[1][1],
                               has_media=False, prompt_tokens=165_078) is chain[2]


def test_a_two_member_chain_reaches_back_to_its_recovered_head():
    """The head failed, the chain advanced, the tail then failed too, and the head's cooldown has
    lapsed meanwhile: reporting exhaustion here would kill the run beside a model that can serve
    it (D318)."""
    chain = [_ref("head"), _ref("tail")]
    failover.mark_failed("ep", "id-head", cooldown_s=0.01)
    assert failover.next_after(chain, chain[0][1], **ANY_REQUEST) is chain[1]
    time.sleep(0.03)                                    # the head recovers
    failover.mark_failed("ep", "id-tail")               # …and the tail dies
    assert failover.next_after(chain, chain[1][1], **ANY_REQUEST) is chain[0], (
        "the chain reported itself exhausted while its head had recovered")


def test_the_mark_follows_the_reach_back_so_later_turns_do_not_re_fail():
    """Every turn re-resolves through `pick`. A reach-back that left the serving mark on the
    dead tail would spend one failed call per turn rediscovering the same exhaustion.
    """
    chain = [_ref("head"), _ref("tail")]
    failover.mark_failed("ep", "id-head", cooldown_s=0.01)
    failover.next_after(chain, chain[0][1], **ANY_REQUEST)
    time.sleep(0.03)
    failover.mark_failed("ep", "id-tail")
    failover.next_after(chain, chain[1][1], **ANY_REQUEST)
    assert failover.pick(chain) is chain[0], "the serving mark stayed on the failed tail"


def test_a_chain_with_a_usable_member_ahead_still_goes_forward():
    """The other half of the predicate: the exception must be unreachable while anything
    forward remains, even when a recovered member sits behind.
    """
    chain = [_ref("head"), _ref("mid"), _ref("tail")]
    failover.mark_failed("ep", "id-head", cooldown_s=0.01)
    time.sleep(0.03)                                    # the head is usable again…
    assert failover.next_after(chain, chain[1][1], **ANY_REQUEST) is chain[2], (
        "a recovered member behind the failure outranked a usable one ahead of it")
    assert failover.pick(chain) is chain[2]


def test_nothing_recovered_behind_it_is_still_exhaustion():
    """The run still dies when the chain really is down."""
    chain = [_ref("head"), _ref("tail")]
    failover.mark_failed("ep", "id-head")               # a full 300 s mark, still cooling
    failover.next_after(chain, chain[0][1], **ANY_REQUEST)
    failover.mark_failed("ep", "id-tail")
    assert failover.next_after(chain, chain[1][1], **ANY_REQUEST) is None


def test_the_head_itself_failing_has_nowhere_to_reach_back_to():
    """A one-member chain, and the first rung of any chain: the reach-back looks at the
    members BEFORE the failure, and there are none."""
    assert failover.next_after([_ref("only")], _ref("only")[1], **ANY_REQUEST) is None


def test_a_durably_exhausted_member_is_never_reached_back_to():
    """The whole reason forward-only exists. A spent allowance stops reading as cooling on
    exactly the same schedule as a transient outage, and refuses exactly as before — so the
    reach-back asks whether the failure OUTLASTS its cooldown, not merely whether the mark
    lapsed.
    """
    chain = [_ref("head"), _ref("tail")]
    failover.mark_failed("ep", "id-head", cooldown_s=0.01, durable=True)
    failover.next_after(chain, chain[0][1], **ANY_REQUEST)
    time.sleep(0.03)
    assert not failover.is_cooling("ep", "id-head"), "the mark must really have lapsed"
    assert failover.is_durable("ep", "id-head")
    failover.mark_failed("ep", "id-tail")
    assert failover.next_after(chain, chain[1][1], **ANY_REQUEST) is None, (
        "a quota-exhausted head was handed the run because its cooldown had expired")


def test_the_durable_mark_latches_against_a_later_transient_failure():
    """A model that answered `insufficient_quota` once must not be made reachable again by a
    plain timeout on the same model a minute later."""
    failover.mark_failed("ep", "m", cooldown_s=0.01, durable=True)
    failover.mark_failed("ep", "m", cooldown_s=0.01)     # a transient one on top
    assert failover.is_durable("ep", "m")


def test_clearing_a_mark_clears_its_durability():
    """`clear` is for a failure later explained by the REQUEST rather than the provider (the
    media fallback). The provider was not at fault, so neither is its allowance."""
    failover.mark_failed("ep", "m", durable=True)
    failover.clear("ep", "m")
    assert not failover.is_durable("ep", "m")


def test_a_spent_allowance_is_classified_durable_and_a_throttle_is_not():
    """Where the distinction is READ: the provider's declared enum, never its prose. A
    per-minute throttle and a weekly quota both arrive as HTTP 429, so the status alone cannot
    decide it, and treating the throttle as durable would strand a model that was only busy.
    """
    quota = EndpointError("429", retryable=True,
                          signal=ErrorSignal(status=429, code="insufficient_quota",
                                             structured=True))
    throttle = EndpointError("429", retryable=True,
                             signal=ErrorSignal(status=429, code="rate_limit_exceeded",
                                                structured=True))
    assert failover.durable_for(quota) is True
    assert failover.durable_for(throttle) is False
    # a rejected credential outlasts a cooldown as surely as a spent quota
    assert failover.durable_for(EndpointError(
        "401", signal=ErrorSignal(status=401, structured=True))) is True
    # and an undecidable failure stays recoverable: one wasted attempt beats a stranded model
    assert failover.durable_for(EndpointError("boom")) is False
    # the engine's own findings (a refusal, an empty reply) are not allowance facts at all
    assert failover.durable_for(EndpointError(
        "refused", signal=ErrorSignal(engine="refusal"))) is False


def test_the_chain_record_says_which_lapsed_marks_were_refused():
    """`cooling: false, durable: true` is the one combination a reader of a chain exhaustion
    would otherwise misread as a member the run could have gone back to."""
    chain = [_ref("head"), _ref("tail")]
    failover.mark_failed("ep", "id-head", cooldown_s=0.01, durable=True)
    time.sleep(0.03)
    state = failover.chain_state(chain)
    assert state[0]["cooling"] is False and state[0]["durable"] is True, state
    assert state[1]["durable"] is False, state


def test_the_reach_back_prefers_a_member_that_can_take_this_request():
    """Images and prompt size travel with the request going backwards too: a text-only rung
    400s on an image turn whichever direction it was reached from."""
    chain = [_ref("textonly", multimodal=False, context_tokens=200_000),
             _ref("roomy", multimodal=True, context_tokens=200_000),
             _ref("tail", multimodal=True, context_tokens=200_000)]
    failover.mark_failed("ep", "id-tail")
    got = failover.next_after(chain, chain[2][1], has_media=True, prompt_tokens=0)
    assert got is chain[1], "an image turn was reached back to a text-only member"


def test_chain_order_decides_between_recovered_members():
    """The configured head is preferred to a rung below it, so the run returns to the model it was
    configured with when it can."""
    chain = [_ref("head"), _ref("mid"), _ref("tail")]
    failover.mark_failed("ep", "id-tail")
    assert failover.next_after(chain, chain[2][1], **ANY_REQUEST) is chain[0]


def test_a_reach_back_cannot_oscillate_within_a_turn():
    """Each failure re-cools the member that produced it, so a member can serve a given turn at
    most twice — once forward, once as the last resort — and the next exhaustion returns None.
    """
    chain = [_ref("head"), _ref("tail")]
    failover.mark_failed("ep", "id-head", cooldown_s=0.01)
    assert failover.next_after(chain, chain[0][1], **ANY_REQUEST) is chain[1]
    time.sleep(0.03)
    failover.mark_failed("ep", "id-tail")
    assert failover.next_after(chain, chain[1][1], **ANY_REQUEST) is chain[0]
    failover.mark_failed("ep", "id-head")               # the reach-back failed too
    assert failover.next_after(chain, chain[0][1], **ANY_REQUEST) is None
