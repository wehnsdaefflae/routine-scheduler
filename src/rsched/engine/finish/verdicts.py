"""The verdict sentences the ENGINE authors when it, not the model, ends a run.

Someone acts on each of them, so each names the right cause: the model that failed AND the one
the operator chose, the first failover rung as well as the last, and policy apart from model
quality. They are the summary of a `failed` run, read by the operator and by the next run.
"""

from __future__ import annotations

from rsched.endpoints.base import EndpointError
from rsched.engine.loop.run_context import RunContext

#: Consecutive turns that each needed schema-rejection retries before the run fails early,
#: rather than limping through its budget at full-prompt retry prices.
SCHEMA_STORM_TURNS = 4


def _serving_model_phrase(ctx: RunContext) -> str:
    """How a failure verdict should NAME the model it is talking about.

    `ctx.main_model` follows every failover switch, so after a failover the sentence names both
    the serving and the configured model and how far down the chain it got; otherwise the
    short form.
    """
    if ctx.failover_rungs and ctx.configured_model and ctx.main_model != ctx.configured_model:
        rungs = "one rung" if ctx.failover_rungs == 1 else f"{ctx.failover_rungs} rungs"
        return (f"the model now serving this run ({ctx.main_model}, {rungs} down the fallback "
                f"chain from the configured {ctx.configured_model})")
    return f"the model ({ctx.main_model})"


def _model_advice(ctx: RunContext) -> str:
    """The "pick a stronger model" clause — dropped when it would be false advice.

    After a failover the configured model was unreachable rather than weak, so the fix is the
    transport or the chain, never the routine's config.
    """
    if ctx.failover_rungs and ctx.configured_model and ctx.main_model != ctx.configured_model:
        return (f". The configured model was not the one that failed, so a stronger model is "
                f"not the remedy — {ctx.configured_model} was unreachable. Check that "
                f"transport and the fallback chain")
    return " — pick a stronger model"


def no_action_verdict(ctx: RunContext, attempts: int) -> str:
    """A turn that spent every schema attempt without an accepted action."""
    return (f"No action was ACCEPTED in {attempts} attempts "
            f"({ctx.schema_retries} rejections this run, {ctx.turn} completed "
            f"turns). The last rejection in the transcript names the wall: "
            f"schema-invalid output means {_serving_model_phrase(ctx)} cannot "
            f"hold the action schema{_model_advice(ctx)}; repeated "
            "capability/grant denials mean the run was boxed in by policy, "
            "and no model change fixes that (R404/F351).")


def storm_verdict(ctx: RunContext) -> str:
    """`SCHEMA_STORM_TURNS` consecutive turns that each needed schema retries."""
    return (f"Schema storm: every one of the last {SCHEMA_STORM_TURNS} "
            f"turns needed schema-rejection retries ({ctx.schema_retries} "
            f"rejections so far from {ctx.main_model}) — "
            f"{_serving_model_phrase(ctx)} cannot reliably hold the action "
            f"schema; failing early instead of burning the budget on "
            f"retries (D87).{_model_advice(ctx)}")


def endpoint_verdict(ctx: RunContext, exc: EndpointError) -> str:
    """A run its transport ended — and, after a failover walk, what began it.

    After a chain walk the error in hand is the LAST rung's; the first rung's is the actionable
    one, so both are named with the rung count.
    """
    hint = (" Check the endpoint's key file under ~/.credentials/ (see config.yaml)."
            if exc.auth else "")
    if first := ctx.first_failover_cause:
        step = "1 rung" if ctx.failover_rungs == 1 else f"{ctx.failover_rungs} rungs"
        return (f"Endpoint failure: the model chain was exhausted after {step}. "
                f"First: {first}. Last: {exc}.{hint}")
    return f"Endpoint failure: {exc}.{hint}"
