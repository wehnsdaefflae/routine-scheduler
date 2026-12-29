"""Moving a turn down the fallback chain when the model serving it fails hard.

A run that fails over still finishes `ok`, so every switch and every exhausted chain is recorded
twice: in the run's transcript, and in the fleet's health stream under the chain's HEAD, where
nothing else would show that the primary stopped serving.
"""

from __future__ import annotations

from rsched.config import ModelRef
from rsched.endpoints import errorsignal, failover
from rsched.endpoints.base import EndpointError
from rsched.engine.context.compaction import estimate_input_tokens
from rsched.health.log import log_health_event

from . import outage, substitution
from .serving import Member, Serving, adopt


def fall_back(loop, serving: Serving, exc: EndpointError) -> bool:
    """Serve the turn from the next usable chain member; False when the chain is exhausted.

    With nothing left forward, that may be a member further UP whose cooldown lapsed and whose
    failure was not durable (`failover.next_after`). With no member at all, a provider outage is
    waited out on the model already serving (`outage.wait_out`) before the run may end.
    """
    ctx, failed = loop.ctx, serving.ref
    # Marked here because the endpoint wrapper only cools transport failures it may retry; a
    # deterministic error or a run of empty replies is visible at this seam alone.
    failover.mark_failed(failed.endpoint, failed.model, cooldown_s=failover.cooldown_for(exc),
                         durable=failover.durable_for(exc))
    # What the request itself needs of whichever model takes it over.
    member = failover.next_after(serving.chain, failed,
                                 has_media=any(m.get("media") for m in loop.messages),
                                 prompt_tokens=estimate_input_tokens(loop.messages))
    if member is None and outage.wait_out(loop, serving, exc):
        return True
    if not ctx.first_failover_cause:
        # Kept for the verdict: when the whole chain dies, the last error is the least useful.
        ctx.first_failover_cause = f"{failed.endpoint}/{failed.model}: {str(exc)[:200]}"
    if member is None:
        _log_chain_exhausted(loop, serving.chain, failed, exc)
        return False
    ctx.failover_rungs += 1
    _record_switch(loop, serving.chain, failed, member[1], exc)
    substitution.announce(loop, serving.chain, failed, member[1], exc)
    adopt(loop, serving, member)
    return True


def _name(ref: ModelRef) -> str:
    return ref.name or ref.model


def _reached_back(chain: list[Member], failed: ModelRef, new: ModelRef) -> bool:
    """Whether this switch moved up the chain, by catalog name. A name the chain does not carry
    reads as an ordinary step down.
    """
    names = [ref.name for _, ref in chain]
    try:
        return names.index(new.name) < names.index(failed.name)
    except ValueError:
        return False


def _record_switch(loop, chain: list[Member], failed: ModelRef, new: ModelRef,
                   exc: EndpointError) -> None:
    """The switch in the transcript (`error` with a `failover` payload) and in the health stream
    (`model_failover`).
    """
    ctx = loop.ctx
    back = _reached_back(chain, failed, new)
    ctx.transcript.event("error", {
        "where": "endpoint",
        "message": (f"{_name(failed)} failed hard: {str(exc)[:300]} "
                    + (f"— nothing left down the chain; reaching BACK to "
                       f"{_name(new)}, whose cooldown has lapsed, rather than "
                       f"reporting the chain exhausted"
                       if back else
                       f"— failing over to {_name(new)}")),
        "failover": {"from": failed.name, "to": new.name,
                     "cooldown_s": failover.COOLDOWN_S,
                     **({"last_resort": True} if back else {})}})
    log_health_event(
        ctx.server.routines_home, "model_failover",
        routine=ctx.routine.slug, run_id=ctx.run_id,
        detail=(f"{_name(failed)} failed hard, serving from "
                f"{_name(new)} instead: {str(exc)[:200]}"),
        model=_name(chain[0][1] if chain else failed),
        from_model=_name(failed), to_model=_name(new),
        reason=_failure_class(exc))


def _failure_class(exc: EndpointError) -> str:
    """What kind of failure this was, from what it declared and never from its prose: `rate_limit`,
    `auth`, `refusal`, `empty`, `server`, or `other` where it declared nothing usable.
    """
    return errorsignal.failover_class(errorsignal.of(exc))


def _log_chain_exhausted(loop, chain: list[Member], failed: ModelRef, exc: Exception) -> None:
    """File `model_chain_exhausted`: every member of the chain failed hard or is cooling.

    `chain_members` says which was which at this moment, and `not_cooling` counts the ones whose
    cooldown had already lapsed. The reach-back takes such a member unless its failure was
    durable, so a count with no durable member beside it is a defect.
    """
    ctx = loop.ctx
    head = _name(chain[0][1] if chain else failed)
    members = failover.chain_state(chain)
    log_health_event(
        ctx.server.routines_home, "model_chain_exhausted",
        routine=ctx.routine.slug, run_id=ctx.run_id,
        detail=(f"every model in {head}'s fallback chain failed or is "
                f"cooling; last was {_name(failed)}: {str(exc)[:200]}"),
        model=head,
        last_model=_name(failed),
        cooldown_s=failover.COOLDOWN_S,
        chain_members=members,
        not_cooling=sum(1 for m in members
                        if not m["cooling"] and m["name"] != _name(failed)))
