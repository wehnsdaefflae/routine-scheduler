"""Model endpoints: TRANSPORTS only. Two chat wires (`wire/`: OpenAI-compatible, Anthropic
Messages) and the decision wire (`decisions`), each one stateless request — never an agent loop.

Around them: what a model name or role resolves to (`resolve`), the registry that pairs it
with its adapter (`registry`), the seam that records,
prices and cools every call (`instrument`, `failover`), what a failure declared (`errorsignal`),
the credential ladder (`credentials`), and what each route publishes about a model (`catalog/`).
"""

from .base import ChatEndpoint, Completion, EndpointError
from .instrument import InstrumentedEndpoint
from .registry import EndpointRegistry, make_endpoint
from .usage import cache_read_share

__all__ = ["ChatEndpoint", "Completion", "EndpointError", "EndpointRegistry",
           "InstrumentedEndpoint", "cache_read_share", "make_endpoint"]
