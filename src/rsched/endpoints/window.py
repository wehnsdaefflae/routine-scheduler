"""A catalog model's effective window, and whether the harness fits in it.

ONE precedence chain sizes a model for the engine and the pickers alike: its own config, then
what its route published (`catalog.limits`), then its endpoint's default, then the floor. The
output reservation comes out of the window, so a model whose reservation fills it cannot run a
single turn: that is refused up front, while a tight fit is only labelled — compaction handles
tight. Nothing here builds a transport, so the pickers work while an endpoint is unreachable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.config.models import DEFAULT_CONTEXT_TOKENS, DEFAULT_MODEL_MAX_TOKENS

from .catalog import limits

if TYPE_CHECKING:
    from rsched.config import EndpointConfig, ModelConfig, ServerConfig

#: Below this input ceiling (tokens) a model runs but compacts from its first replies. Labelled
#: in the picker; the user may still pick it.
TIGHT_INPUT_TOKENS = 15_000


def window_ceiling_tokens(context_tokens: int, max_output_tokens: int) -> int:
    """The input tokens a window leaves once the output is reserved, never negative."""
    return max(0, context_tokens - max_output_tokens)


def effective_window_pair(mc: ModelConfig, ep: EndpointConfig | None,
                          found: dict | None = None) -> tuple[int, int]:
    """`(context_tokens, max_output_tokens)` for one catalog model on its serving endpoint
    (`ep` may be missing), with `found` its discovered limits row. A value typed on the model
    is deliberate, so discovery never overrules it; an endpoint's value is a default the
    provider's answer replaces.
    """
    found = found or {}
    context = (mc.context_tokens or limits.window_tokens(found)
               or (ep.context_tokens if ep else 0) or DEFAULT_CONTEXT_TOKENS)
    max_out = (mc.max_tokens or found.get("max_output_tokens")
               or (ep.max_tokens if ep else None) or DEFAULT_MODEL_MAX_TOKENS)
    return context, max_out


def discovered(server: ServerConfig, mc: ModelConfig) -> dict:
    """One model's discovered limits row, or {}. A server without a `routines_home` has no
    cache to read, which is simply "nothing discovered".
    """
    home = getattr(server, "routines_home", None)
    return (limits.lookup(home, mc.endpoint, mc.model) or {}) if home else {}


def fit_fields(mc: ModelConfig, ep: EndpointConfig | None, found: dict | None = None) -> dict:
    """The window-sizing fields every picker payload carries for one model. `window_source`
    says where the window came from, so the Settings card can name it instead of showing an
    empty box; `fit` is "ok", "tight" or "impossible".
    """
    found = found or {}
    context, max_out = effective_window_pair(mc, ep, found)
    ceiling = window_ceiling_tokens(context, max_out)
    return {
        "context_tokens": context,
        "max_output_tokens": max_out,
        "input_ceiling_tokens": ceiling,
        "window_source": ("config" if mc.context_tokens
                          else found.get("source") or ("endpoint" if ep and ep.context_tokens
                                                       else "floor")),
        "provider_context_tokens": found.get("context_tokens"),
        "provider_max_output_tokens": found.get("provider_max_output_tokens"),
        "fit": ("impossible" if ceiling <= 0
                else "tight" if ceiling < TIGHT_INPUT_TOKENS else "ok"),
    }


def model_window_problem(server: ServerConfig, name: str) -> str | None:
    """The refusal for a catalog model that cannot run the harness at all, else None. A name
    the catalog does not carry is the caller's own, earlier validation.
    """
    mc = server.models[name]
    context, max_out = effective_window_pair(mc, server.endpoints.get(mc.endpoint),
                                             discovered(server, mc))
    if window_ceiling_tokens(context, max_out) > 0:
        return None
    return (f"model {name!r} cannot run a single turn: its context window "
            f"({context:,} tokens) minus its max output tokens ({max_out:,}) "
            "leaves no room for input — every completion would overflow the window. "
            "Pick a larger-window model, or lower this model's max_tokens under "
            "Settings → Models.")


def window_meta(server: ServerConfig) -> dict[str, dict]:
    """`fit_fields` for every catalog model, by name."""
    return {name: fit_fields(mc, server.endpoints.get(mc.endpoint), discovered(server, mc))
            for name, mc in server.models.items()}
