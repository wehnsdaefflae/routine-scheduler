"""Model failover: which member of a fallback chain serves, and which ones to avoid.

A chain is `EndpointRegistry.resolve_chain`'s list of (endpoint, ModelRef), head first. A hard
failure COOLS its (endpoint, provider model) for a while, and `pick` skips cooling members. Which
member is SERVING a chain moves FORWARD only, and only `next_after` moves it: a cooldown lapses
but a spent allowance does not, so drifting back would hand a run to a dead head at every lapse.
The one look back is the last resort — nothing forward is left — and never to a member whose
failure was DURABLE. All state is process-local: a fresh run probes the head again.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

from . import errorsignal

if TYPE_CHECKING:
    from rsched.config import ModelRef

#: How long a hard-failed (endpoint, model) is avoided: long enough that a run does not re-probe
#: a dead provider every turn, short enough that a recovered one is back within minutes.
COOLDOWN_S = 300.0

_lock = threading.Lock()
#: (endpoint, provider model id) → monotonic deadline. Keyed by provider model, so a failure
#: does not blind the endpoint's other models, while one model under two catalog names shares it.
_cooling: dict[tuple[str, str], float] = {}
#: Chain head (endpoint, model id) → the CATALOG name of the member serving that chain. By
#: name, because a chain stepping down in effort holds one provider model twice.
_serving: dict[tuple[str, str], str] = {}
#: (endpoint, model id) whose failure outlasts its cooldown. It latches: a later timeout on the
#: same model does not make a spent allowance reachable again.
_durable: set[tuple[str, str]] = set()


def mark_failed(endpoint: str, model: str, *, cooldown_s: float = COOLDOWN_S,
                durable: bool = False) -> None:
    """Start (or refresh) the cooldown after a hard failure. `durable` records that the failure
    will still refuse once the cooldown lapses (`errorsignal.durable_exhaustion`).
    """
    with _lock:
        _cooling[(endpoint, model)] = time.monotonic() + cooldown_s
        if durable:
            _durable.add((endpoint, model))


def cooldown_for(exc: BaseException) -> float:
    """How long to avoid a model that just failed: the default, or the provider's `Retry-After`
    when that asks for longer — re-probing before then is a guaranteed failure.
    """
    return max(COOLDOWN_S, float(getattr(exc, "retry_after", None) or 0.0))


def durable_for(exc: BaseException) -> bool:
    """Whether the failure that just happened will still refuse once its cooldown lapses."""
    return errorsignal.durable_exhaustion(errorsignal.of(exc))


def clear(endpoint: str, model: str) -> None:
    """Lift a cooldown and its durable mark early — for a failure later explained by something
    other than the provider (the image was the problem, not the endpoint).
    """
    with _lock:
        _cooling.pop((endpoint, model), None)
        _durable.discard((endpoint, model))


def is_cooling(endpoint: str, model: str) -> bool:
    """Whether the cooldown is still running. An expired mark is dropped on the way."""
    with _lock:
        deadline = _cooling.get((endpoint, model))
        if deadline is None:
            return False
        if time.monotonic() >= deadline:
            del _cooling[(endpoint, model)]
            return False
        return True


def is_durable(endpoint: str, model: str) -> bool:
    """Whether this member's failure outlasts its cooldown. Not a cooling test: a durably
    failed member stops reading as cooling the moment its deadline lapses.
    """
    with _lock:
        return (endpoint, model) in _durable


def reset() -> None:
    """Drop every cooldown, serving mark and durable mark (tests)."""
    with _lock:
        _cooling.clear()
        _serving.clear()
        _durable.clear()


def _id(ref: ModelRef) -> tuple[str, str]:
    return (ref.endpoint, ref.model)


def chain_state[E](chain: list[tuple[E, ModelRef]]) -> list[dict]:
    """Per member: its name, whether it is cooling, the seconds left and whether its failure is
    durable — the record a chain exhaustion leaves behind.

    Read-only: it never clears an expired mark, so it cannot change what the next `pick` sees.
    `cooling: false, durable: true` is a member the chain could NOT have gone back to.
    """
    now = time.monotonic()
    out: list[dict] = []
    with _lock:
        for _, ref in chain:
            deadline = _cooling.get(_id(ref))
            left = (deadline - now) if deadline is not None else 0.0
            out.append({"name": ref.name or ref.model,
                        "cooling": left > 0,
                        "cooldown_left_s": round(left, 1) if left > 0 else 0.0,
                        "durable": _id(ref) in _durable})
    return out


def _index_of[E](chain: list[tuple[E, ModelRef]], mark: str | None) -> int:
    """Where the member named `mark` sits — 0 for no mark, and for a name the chain no longer
    carries (it was re-resolved after a config edit; the head is the safe reading).
    """
    if not mark:
        return 0
    return next((i for i, (_, ref) in enumerate(chain) if ref.name == mark), 0)


def _serve[E](chain: list[tuple[E, ModelRef]], index: int, *, backward: bool = False) -> None:
    """Record chain[index] as the member serving this chain. Forward only, unless `backward`
    (the last resort). Read and write are ONE critical section: the archival thread reaches
    this module as well as the turn loop.
    """
    head = _id(chain[0][1])
    with _lock:
        if backward or index > _index_of(chain, _serving.get(head)):
            _serving[head] = chain[index][1].name


def fits(ref: ModelRef, *, has_media: bool, prompt_tokens: int) -> bool:
    """Whether this member can take the request the failed one was holding, as it stands: a
    text-only member refuses images, and the prompt must fit the window minus the output cap.

    `prompt_tokens` is the engine's estimate; 0 means unmeasured and skips the size test. A
    PREFERENCE, never a veto: the engine can repair both properties (`next_after`).
    """
    if has_media and not ref.multimodal:
        return False
    return not (prompt_tokens
                and prompt_tokens > max(0, ref.context_tokens - ref.max_tokens))


def _first_fitting[E](chain: list[tuple[E, ModelRef]], candidates: list[int], *,
                      has_media: bool, prompt_tokens: int) -> int:
    """The first candidate that `fits`, else the first one: chain order decides, and a misfit
    is still better than reporting the chain exhausted.
    """
    return next((i for i in candidates
                 if fits(chain[i][1], has_media=has_media, prompt_tokens=prompt_tokens)),
                candidates[0])


def pick[E](chain: list[tuple[E, ModelRef]]) -> tuple[E, ModelRef]:
    """The member serving this chain: the first at or after the serving mark that is not
    cooling. When all of those are cooling, the marked member itself — a run must never stall
    on cooldown bookkeeping, and the provider may have recovered.
    """
    with _lock:
        start = _index_of(chain, _serving.get(_id(chain[0][1])))
    for i in range(start, len(chain)):
        if not is_cooling(*_id(chain[i][1])):
            return chain[i]
    return chain[start]


def next_after[E](chain: list[tuple[E, ModelRef]], failed: ModelRef, *,
                  has_media: bool, prompt_tokens: int) -> tuple[E, ModelRef] | None:
    """The member to continue on after `failed` (already marked cooling), which becomes the
    chain's serving mark; None when the chain is exhausted.

    Forward first: the members after `failed` that are not cooling. Only when none is left, one
    look BACK: an earlier member is reachable if it is not cooling AND its failure was not
    durable (an untried rung counts). It cannot oscillate — every failure re-cools the member
    that produced it, so a member serves a turn at most once forward and once as last resort.
    """
    idx = next((i for i, (_, ref) in enumerate(chain) if ref.name == failed.name), None)
    if idx is None:
        return None
    forward = [i for i in range(idx + 1, len(chain)) if not is_cooling(*_id(chain[i][1]))]
    if forward:
        chosen = _first_fitting(chain, forward, has_media=has_media,
                                prompt_tokens=prompt_tokens)
        _serve(chain, chosen)
        return chain[chosen]
    behind = [i for i in range(idx)
              if not is_cooling(*_id(chain[i][1])) and not is_durable(*_id(chain[i][1]))]
    if not behind:
        return None
    chosen = _first_fitting(chain, behind, has_media=has_media, prompt_tokens=prompt_tokens)
    # The mark has to move back with it: every later turn re-resolves through `pick`, and left
    # on the member that just failed it would spend one dead call per turn.
    _serve(chain, chosen, backward=True)
    return chain[chosen]
