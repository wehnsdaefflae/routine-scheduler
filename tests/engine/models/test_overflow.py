"""A prompt that did not fit is a fault of the REQUEST, so the same model is asked again with a
smaller one and the fallback chain never moves. The provider's own figure is the window from then
on: it corrects a catalog entry that claims more, and it belongs to that route alone. An overflow
is told from what the failure declared, never from a sentence that happens to state two counts."""

from __future__ import annotations

import json

import pytest

from chain_registry import VALID, ChainRegistry
from helpers import transcript_events
from loop_endpoints import FakeEndpoint, fake_loop
from rsched.config import ModelRef
from rsched.endpoints import errorsignal, failover
from rsched.endpoints.base import EndpointError
from rsched.engine.context.compaction import estimate_input_tokens
from rsched.engine.models.completion import next_action
from rsched.engine.models.overflow import parse_overflow_pair

#: A window small enough that an oversize prompt costs milliseconds to build and measure.
WINDOW = 100_000
TOO_LONG = "x" * (5 * WINDOW)
OVERSIZE = ('claude-proxy: HTTP 400: {"type":"error","error":{"type":"invalid_request_error",'
            f'"message":"prompt is too long: 104538 tokens > {WINDOW} maximum"}}}}')

#: An OpenAI-shaped rejection whose stated window is far under the catalog's.
STATED = 65_536
SMALLER_WINDOW = ("This model's maximum context length is 65536 tokens. However, you requested "
                  "81746 tokens (65362 in the messages, 16384 in the completion). Please reduce "
                  "the length of the messages or completion. (context_length_exceeded)")

#: Failures that quote "N tokens > M" and are no context fault. Reading one as an overflow pins
#: the run's window to a per-minute budget or a balance, and suppresses the failover it needed.
QUOTED_PAIRS = [
    pytest.param('claude-proxy: HTTP 429: {"type":"error","error":{"type":'
                 '"rate_limit_error","message":"Request too large for claude-opus-5: '
                 '32000 tokens > 30000 maximum tokens per minute"}}', id="429 per minute"),
    pytest.param("codex-proxy: HTTP 402: too many tokens requested for your balance: "
                 "900000 tokens > 100000 maximum affordable", id="402 balance"),
    pytest.param('proxy: HTTP 401: unauthorized; request body began "my context window '
                 'notes: 5000 tokens > 4000 maximum"', id="401 quoting the body"),
]


@pytest.fixture(autouse=True)
def _clean_cooldowns():
    failover.reset()
    yield
    failover.reset()


# --- reading the rejection -----------------------------------------------------------------

@pytest.mark.parametrize(("text", "pair"), [
    pytest.param('claude-proxy: HTTP 400: {"type":"error","error":{"type":'
                 '"invalid_request_error","message":"prompt is too long: 1045385 tokens '
                 '> 1000000 maximum"}}', (1_045_385, 1_000_000), id="anthropic"),
    pytest.param('claude: HTTP 400: {"type":"error","error":{"type":"string_above_max_length",'
                 '"message":"input exceeds the maximum: 1200000 tokens > 1000000"}}',
                 (1_200_000, 1_000_000), id="declared by its type"),
    pytest.param(SMALLER_WINDOW, (None, STATED), id="openai"),
    pytest.param('prov: HTTP 400: {"error":{"code":"context_length_exceeded","message":"request '
                 'exceeds the context window of 32768 tokens"}}', (None, 32_768),
                 id="declared by its code"),
])
def test_an_overflow_gives_the_figures_it_states(text, pair):
    """A vendor wording no list covers is still an overflow, by its declared type or code."""
    assert errorsignal.is_overflow(errorsignal.of(text))
    assert parse_overflow_pair(text) == pair


@pytest.mark.parametrize("text", [
    *QUOTED_PAIRS,
    pytest.param('prov: HTTP 400: {"error":{"code":"billing_hard_limit_reached","message":'
                 '"maximum context length is 8192 tokens for your current plan"}}',
                 id="a billing cap in context words"),
    pytest.param("boom 401 unauthorized", id="an auth failure"),
    pytest.param("context_length_exceeded", id="an overflow that states no figure"),
])
def test_a_failure_that_is_no_overflow_or_states_no_figure_gives_none(text):
    """Classification cannot rest on prose."""
    assert parse_overflow_pair(text) == (None, None)


# --- a prompt over the window the catalog states correctly ---------------------------------

def _oversize(make_routine, replies, name, **registry):
    """A loop over a prompt ~1.4 times WINDOW: `(loop, head, tail)`."""
    head, tail = FakeEndpoint(replies), FakeEndpoint([VALID])
    loop = fake_loop(make_routine, ChainRegistry(head, tail, name=name, window=WINDOW, **registry))
    loop.messages.append({"role": "user", "content": TOO_LONG})
    return loop, head, tail


def test_the_same_model_answers_a_smaller_prompt(make_routine):
    """Another model would be handed the same prompt, or answer from a truncated one. The healthy
    model is not cooled either: every other run would pay for a prompt this one composed."""
    loop, head, tail = _oversize(make_routine, [EndpointError(OVERSIZE), VALID], "same-model")
    before = estimate_input_tokens(loop.messages)
    assert before > WINDOW
    assert next_action(loop)[0]["kind"] == "read_file"
    assert (head.calls, tail.calls) == (2, 0)
    assert estimate_input_tokens(loop.messages) <= WINDOW
    assert not failover.is_cooling("same-model", "head-model")


def test_a_second_rejection_gets_a_second_shrink(make_routine):
    """The provider's tokenizer may count heavier than the estimate, so one shrink to the stated
    maximum can still be over it."""
    loop, head, tail = _oversize(
        make_routine, [EndpointError(OVERSIZE), EndpointError(OVERSIZE), VALID], "twice")
    assert next_action(loop)[0]["kind"] == "read_file"
    assert (head.calls, tail.calls) == (3, 0)


def test_the_shrink_allowance_is_per_turn_not_per_run(make_routine):
    """A long run that recovered cleanly twice still recovers the third time."""
    loop, head, tail = _oversize(make_routine, [EndpointError(OVERSIZE), VALID] * 3, "per-turn")
    for _turn in range(3):
        loop.messages.append({"role": "user", "content": TOO_LONG})
        assert next_action(loop)[0]["kind"] == "read_file"
    assert (head.calls, tail.calls) == (6, 0)


@pytest.mark.parametrize("tail_window", [WINDOW, 5 * WINDOW], ids=["the same", "a larger one"])
def test_a_prompt_that_stays_too_long_ends_the_turn_naming_its_size(make_routine, tail_window):
    """The honest outcome is a failure that says what it was. A larger window further down the
    chain does not earn a failover: that would silently change the model the run thinks on."""
    loop, _head, tail = _oversize(make_routine, [EndpointError(OVERSIZE)], "floor",
                                  tail_window=tail_window)
    with pytest.raises(EndpointError, match=r"shrink attempts \([\d,]+ estimated tokens"):
        next_action(loop)
    assert tail.calls == 0


def test_a_shrink_that_did_not_help_leaves_no_window_behind(make_routine):
    """An override is re-applied to every later pick of the model, so one written on the way to a
    failure would clamp the rest of the run to a window no provider stated."""
    head, tail = FakeEndpoint([EndpointError(OVERSIZE)]), FakeEndpoint([VALID])
    loop = fake_loop(make_routine, ChainRegistry(head, tail, name="no-residue", window=WINDOW))
    with pytest.raises(EndpointError, match="cannot be shrunk further"):
        next_action(loop)
    assert (head.calls, tail.calls) == (1, 0)
    assert not getattr(loop, "_window_overrides", None)


@pytest.mark.parametrize("text", [
    *QUOTED_PAIRS,
    pytest.param("codex-proxy: HTTP 429: usage_limit_reached", id="429 usage limit"),
    pytest.param("boom 500 internal", id="500"),
])
def test_a_fault_of_the_endpoint_still_fails_over(make_routine, text):
    """The control: another model genuinely can serve these, the failed one is cooled, and the
    run's window is left alone."""
    head, tail = FakeEndpoint([EndpointError(text)]), FakeEndpoint([VALID])
    loop = fake_loop(make_routine, ChainRegistry(head, tail, name="endpoint-fault"))
    assert next_action(loop)[0]["kind"] == "read_file"
    assert (head.calls, tail.calls) == (1, 1)
    assert failover.is_cooling("endpoint-fault", "head-model")
    assert not getattr(loop, "_window_overrides", None)


# --- a catalog that claims more than the provider enforces ---------------------------------

class _TwoRoutes(ChainRegistry):
    """The head's model under a second endpoint as the chain's other member, both claiming
    250,000 tokens."""

    def for_model_chain(self, kind, models, efforts):
        head = self.for_model(kind, models, efforts)
        return [head, (self.tail_ep, ModelRef("other-route", head[1].model, name="Other",
                                              context_tokens=250_000, max_tokens=16_384))]


def _lying_catalog(make_routine, replies):
    head = FakeEndpoint(replies)
    loop = fake_loop(make_routine, _TwoRoutes(head, FakeEndpoint([VALID]), name="main-ep",
                                              window=250_000))
    loop.messages.append({"role": "user", "content": "x" * 400_000})
    return loop, head


def test_the_provider_s_window_replaces_the_catalog_s_for_that_route(make_routine):
    """The run works to the stated figure on every later pick, the prompt is fitted under it with
    the output reserved, and the catalog entry to fix is named. The same model behind another
    endpoint keeps its own window (F278)."""
    from rsched.engine.prompt.window import override_window

    loop, head = _lying_catalog(make_routine, [EndpointError(SMALLER_WINDOW), VALID])
    assert next_action(loop)[0]["kind"] == "read_file"
    assert head.calls == 2
    assert estimate_input_tokens(loop.messages) <= STATED - 16_384
    routes = [ref for _ep, ref in loop.ctx.registry.for_model_chain("main", {}, {})]
    assert [override_window(loop, ref).context_tokens for ref in routes] == [STATED, 250_000]
    guard = next(e["payload"]["window_guard"] for e in transcript_events(loop.ctx.run_dir)
                 if e["type"] == "compaction" and "window_guard" in e["payload"])
    assert (guard["configured_tokens"], guard["corrected_tokens"]) == (250_000, STATED)
    health = loop.ctx.server.routines_home / ".control" / "health-events.jsonl"
    rows = [json.loads(line) for line in health.read_text(encoding="utf-8").splitlines()]
    assert "model_window_corrected" in [row["event"] for row in rows]


def test_a_prompt_over_the_corrected_window_never_loops(make_routine):
    """One correction, one retry, then the honest failure: a short prompt has nothing to give."""
    head = FakeEndpoint([EndpointError(SMALLER_WINDOW)])
    loop = fake_loop(make_routine, _TwoRoutes(head, FakeEndpoint([VALID]), name="main-ep",
                                              window=250_000))
    with pytest.raises(EndpointError, match="cannot be shrunk further"):
        next_action(loop)
    assert head.calls == 2


def test_a_stated_maximum_the_catalog_already_has_corrects_nothing(make_routine):
    """The catalog is truthful, so there is no entry to fix; an unshrinkable prompt is refused
    once and never sent again."""
    head = FakeEndpoint([EndpointError(
        'prov: HTTP 400: {"error":{"code":"context_length_exceeded","message":"maximum '
        'context length is 250000 tokens"}}')])
    loop = fake_loop(make_routine, _TwoRoutes(head, FakeEndpoint([VALID]), name="main-ep",
                                              window=250_000))
    with pytest.raises(EndpointError, match="too long"):
        next_action(loop)
    assert head.calls == 1
    assert not getattr(loop, "_window_overrides", None)
