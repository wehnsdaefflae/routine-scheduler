"""The experiments a playground conversation may run, the `playground:` block that switches
them on, the query each one builds from a turn, and the firing log beside the run.

The block is read from the conversation's OWN `routine.yaml`, never through `RoutineConfig`, so
the production config model is untouched by the experiment. Absent, malformed or not `on`, it
reads as empty: a run that did not ask for the layer is exactly a production run.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from rsched.core.paths import append_jsonl

#: Action kinds that ARE manual re-implementation — where a util the library already has is
#: most likely being written by hand. The util hint fires only after one of these.
MANUAL_KINDS = frozenset({"shell", "script", "write_util"})

#: The default floor a hit must clear to be worth a line: a wrong pointer teaches the run to
#: ignore the layer. No single value separates true hits from coincidence on the lexical
#: backend, which is why a conversation may set its own (`min_score`).
MIN_SCORE = 1.4

#: Turns between firings of one feature. A run working one subject should be told once.
COOLDOWN = 6


@dataclass(frozen=True)
class Feature:
    """One experiment: the components its query reads and the stores it ranks."""

    slug: str
    title: str
    about: str
    components: str      # the query recipe, e.g. "A+O"
    stores: tuple[str, ...]


FEATURES: dict[str, Feature] = {
    "util-hint": Feature(
        slug="util-hint", title="Util hint on the observation tail",
        about="After a shell/script/write_util turn, name one util whose subject matches what "
              "the run just did by hand. Queries the evidential components (what was actually "
              "done and what came back), not the intention — a run re-implementing a util "
              "does not intend to.",
        components="A+O", stores=("utils",)),
    "memory-hint": Feature(
        slug="memory-hint", title="Memory-note pointer on the observation tail",
        about="Name a memory note whose `about` line matches the situation. Memory is "
              "pull-only today: a note the run never thinks to look for is a note it does not "
              "have. Queries the observation and the run's reading of it, which is where a "
              "surprise or a dead end shows up.",
        components="O+R", stores=("memory",)),
    "intent-field": Feature(
        slug="intent-field", title="Ask for a separate `intention` line",
        about="Append a standing instruction that the run state its next intention as one "
              "clause. Makes the query signal a clean clause rather than mixed "
              "reflection+intention prose, which a dense embedding would average into a "
              "centroid near neither subject.",
        components="I", stores=()),
}


def enabled_features(cfg: Any) -> list[Feature]:
    """The features the conversation `cfg` runs with — [] for anything not switched on. An
    unknown slug is ignored, so a block written by a newer build stays usable.
    """
    wanted = _block(getattr(cfg, "dir", None)).get("features")
    slugs = [str(s) for s in wanted] if isinstance(wanted, list) else []
    return [FEATURES[s] for s in slugs if s in FEATURES]


def min_score(cfg: Any) -> float:
    """This conversation's floor — `playground: {min_score: 1.1}`, else `MIN_SCORE`."""
    block = _block(getattr(cfg, "dir", None))
    try:
        return float(block.get("min_score", MIN_SCORE))
    except (TypeError, ValueError):
        return MIN_SCORE


def _block(conv_dir: Path | str | None) -> dict:
    """The `playground: {on, features, min_score}` block of the conversation's routine.yaml —
    {} when there is none, it is unreadable, or it is not marked `on`.
    """
    if not conv_dir:
        return {}
    try:
        raw = yaml.safe_load((Path(conv_dir) / "routine.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    block = raw.get("playground") if isinstance(raw, dict) else None
    if not isinstance(block, dict) or not block.get("on"):
        return {}
    return block


def firings_path(run_dir: Path) -> Path:
    """Where a playground run records what it surfaced — beside the run, not in a shared store."""
    return Path(run_dir) / "playground-firings.jsonl"


def log_firing(run_dir: Path, payload: dict) -> None:
    """Append one firing record. Never raises: a logging failure must not change a run."""
    try:
        append_jsonl(firings_path(run_dir), {"at": time.time(), **payload})
    except (OSError, TypeError, ValueError):
        pass


def query_text(components: str, action: dict, obs: dict, canon: Callable[[dict], str]) -> str:
    """The query for a recipe, built from what a turn carries. `canon` renders the action
    (the engine's canonical action string, passed in because the engine sits above this
    package). `R` and `I` both read `say`: the composition has no separate intention, which is
    the conflation `intent-field` exists to remove.
    """
    parts: list[str] = []
    for comp in components.split("+"):
        if comp == "A":
            parts.append(canon(action))
        elif comp == "O":
            parts.append(_obs_text(obs))
        elif comp in ("R", "I"):
            parts.append(str(action.get("say") or ""))
    return " ".join(p for p in parts if p)


def _obs_text(obs: dict) -> str:
    """The observation as query material: its own text fields, never its bytes."""
    keys = ("name", "error", "stdout", "stderr", "listing", "summary", "brief")
    out: list[str] = [str(obs.get("kind") or ""),
                      *(str(obs[k])[:2000] for k in keys
                        if obs.get(k) and isinstance(obs.get(k), str))]
    return " ".join(out)
