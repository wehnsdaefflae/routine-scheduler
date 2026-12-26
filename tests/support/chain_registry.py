"""A registry that fails over along a chain of scripted endpoints, and a valid action reply for
them to give."""

from __future__ import annotations

from rsched.config import ModelRef
from rsched.endpoints.base import Completion

VALID = Completion(text="", parsed={"kind": "read_file", "path": "state/probe.txt",
                                    "say": "reading"}, usage={"in": 1, "out": 1})


class ChainRegistry:
    """A two-member chain whose head's catalog window MATCHES the provider's real maximum, so a
    guard that only distrusts the config does not catch it."""

    def __init__(self, head_ep, tail_ep, name="oversize-ep"):
        self.head_ep, self.tail_ep, self.name = head_ep, tail_ep, name

    def for_model(self, kind, models, efforts):
        return self.head_ep, ModelRef(self.name, "head-model", name="Head",
                                      context_tokens=1_000_000, max_tokens=16_384)

    def for_model_chain(self, kind, models, efforts):
        return [self.for_model(kind, models, efforts),
                (self.tail_ep, ModelRef(self.name + "-b", "tail-model", name="Tail",
                                        context_tokens=1_000_000, max_tokens=16_384))]

    def for_uncensored(self, models, efforts):
        return None


# The names these builders had; an importer still using one moves to the name on the right.
_ChainRegistry = ChainRegistry
