"""A loop over a prompt of a known size, for the tests that measure what a turn costs and how
the prompt is cut into segments."""

from __future__ import annotations

from loop_endpoints import FakeEndpoint, FakeRegistry, fake_loop
from rsched.config import ModelRef

REF = ModelRef("calib-ep", "calib-model", context_tokens=200_000, max_tokens=1_000)


class _CalibRegistry(FakeRegistry):
    """Serves REF for the run's turns — a big honest window, so the only thing that can
    move the compaction gate in these tests is the measured ratio."""

    def for_model(self, kind, models, efforts):
        if kind == "tool_call":
            return super().for_model(kind, models, efforts)
        return self.main_ep, REF

    def for_model_chain(self, kind, models, efforts):
        return [(self.main_ep, REF)]


def loop_with_prompt(make_routine, ep=None, *, messages: int = 40, body: int = 10_000):
    """A run whose prompt has a compactable middle and sits well under the uncached 0.6
    gate BY ESTIMATE, so only a measured ratio can
    take it over."""
    loop = fake_loop(make_routine, _CalibRegistry(ep if ep is not None else FakeEndpoint([])))
    loop.messages = [{"role": "user" if i % 2 else "assistant", "content": "x" * body}
                     for i in range(messages)]
    # the WINDOW is the gate under test, not the token budget's own ">10% of what is left
    # per turn" cap (the fixture routine allows 100k tokens in total); the fixture recipe has
    # no stages, so no stage boundary can take a pass either
    loop.ctx.budgets.max_total_tokens = -1
    return loop


# The names these builders had; an importer still using one moves to the name on the right.
_loop_with_prompt = loop_with_prompt
