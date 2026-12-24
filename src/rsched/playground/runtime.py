"""The one function the ENGINE calls — `at_observation`, asked once per observation.

The contract is narrow, because this is experimental code inside the live process:

* it returns a string, "" meaning "add nothing" — the production behaviour;
* it NEVER raises: every failure returns "" and is logged as a firing with an `error`;
* it touches no shared store: the index is built per run and held in memory, firings are
  written beside the run.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from weakref import WeakKeyDictionary

from .features import (
    COOLDOWN,
    MANUAL_KINDS,
    Feature,
    enabled_features,
    log_firing,
    min_score,
    query_text,
)
from .scoring import Hit, LexicalBackend
from .stores import Condition, load_all

log = logging.getLogger("rsched.playground")


@dataclass
class _RunState:
    """What the layer remembers within one run."""

    after: dict[str, int] = field(default_factory=dict)   # feature slug → turn it may fire again
    index: list[Condition] | None = None                   # every condition, loaded once
    standing: set[str] = field(default_factory=set)        # standing instructions already given


#: One state per engine loop, dropped with it: the layer keeps its memory to itself rather than
#: writing attributes onto the engine's object.
_STATES: WeakKeyDictionary[Any, _RunState] = WeakKeyDictionary()


def at_observation(loop: Any, action: dict, obs: dict, canon: Callable[[dict], str]) -> str:
    """What the playground features add to THIS observation — "" for a production run.

    `canon` is the engine's canonical rendering of an action, passed in because the engine sits
    above this package. Guarded whole: the engine must learn no failure mode from an experiment.
    """
    try:
        return _at_observation(loop, action, obs, canon)
    except Exception as exc:
        log.warning("playground layer suppressed: %s", exc, exc_info=exc)
        try:
            log_firing(loop.ctx.run_dir, {"error": str(exc), "turn": loop.ctx.turn})
        except Exception:
            pass
        return ""


def _at_observation(loop: Any, action: dict, obs: dict, canon: Callable[[dict], str]) -> str:
    features = enabled_features(loop.ctx.routine)
    if not features:
        return ""
    state = _STATES.setdefault(loop, _RunState())
    text = ""
    for feature in features:
        if feature.slug == "intent-field":
            text += _standing(loop, state, feature)
            continue
        if feature.slug == "util-hint" and str(action.get("kind")) not in MANUAL_KINDS:
            continue
        # The cooldown is the CHANNEL's: the observation tail is attention shared with budget
        # warnings and rule assists, and a layer firing every turn spends what they need.
        if loop.ctx.turn < state.after.get(feature.slug, 0):
            continue
        text += _hint(loop, state, feature, query_text(feature.components, action, obs, canon))
    return text


def _standing(loop: Any, state: _RunState, feature: Feature) -> str:
    """A once-per-run instruction, appended the first time the feature is reached."""
    if feature.slug in state.standing:
        return ""
    state.standing.add(feature.slug)
    log_firing(loop.ctx.run_dir, {"feature": feature.slug, "turn": loop.ctx.turn,
                                  "kind": "standing"})
    return ("\n[PLAYGROUND · intent-field] From here on, end your `say` with one clause on its "
            "own line beginning `INTENT:` — what you are trying to accomplish NEXT, not what "
            "this action did. It is read as the query for the helper layer, so keep it free of "
            "reflection on the result.")


def _hint(loop: Any, state: _RunState, feature: Feature, query: str) -> str:
    """One retrieval firing: rank, floor, cooldown, log, render."""
    if not query.strip():
        return ""
    hits = _rank(loop, state, feature, query)
    if not hits:
        return ""
    top = hits[0]
    floor = min_score(loop.ctx.routine)
    if top.score < floor:
        log_firing(loop.ctx.run_dir, {"feature": feature.slug, "turn": loop.ctx.turn,
                                      "kind": "below_floor", "query": query[:400],
                                      "floor": floor, "best": top.as_dict()})
        return ""
    state.after[feature.slug] = loop.ctx.turn + COOLDOWN
    log_firing(loop.ctx.run_dir, {"feature": feature.slug, "turn": loop.ctx.turn,
                                  "kind": "fired", "query": query[:400],
                                  "components": feature.components, "hit": top.as_dict(),
                                  "runner_up": hits[1].as_dict() if len(hits) > 1 else None})
    return _render(feature, top)


def _render(feature: Feature, hit: Hit) -> str:
    if feature.slug == "util-hint":
        return (f"\n[PLAYGROUND · util-hint] You just did this by hand. `{hit.ident}` may "
                f"already cover it: {hit.detail or hit.condition[:200]}. "
                f'`util name=list args=["{hit.ident}"]` shows its exact usage. '
                f"Ignore this if it does not fit — it is a suggestion from an experiment.")
    if feature.slug == "memory-hint":
        owner = f" (in {hit.owner})" if hit.owner else ""
        return (f"\n[PLAYGROUND · memory-hint] A note of yours may bear on this: "
                f"`{hit.ident}`{owner} — {hit.detail or hit.condition[:200]}. "
                f'`memory_read name="{hit.ident}"` opens it.')
    return ""


def _rank(loop: Any, state: _RunState, feature: Feature, query: str) -> list[Hit]:
    """Rank the feature's stores, loading the index once per run. Lexical only: a live turn
    must not wait on a network call to a provider.
    """
    if state.index is None:
        server = loop.ctx.server
        state.index = load_all(server.libraries_home, server.routines_home)
    items = [c for c in state.index if c.store in feature.stores]
    return LexicalBackend().rank(query, items, limit=3)
