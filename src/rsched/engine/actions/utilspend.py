"""A util's MODEL SPEND, booked against the run that called it.

A util call books nothing by itself, so the engine hands the util a SINK PATH in its
environment; a util that made model calls appends one JSON object per call there, and the
engine folds what it finds through `ctx.add_usage`, the single writer of a run's usage. A file
and not stdout: stdout is the util's ANSWER, and the sink is out of band so every call form
reports the same way. It NEVER fails a call — a missing or hostile sink books nothing.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rsched.execution import exchange

#: env var naming the file a util appends its model-spend readings to. The NAME is the contract:
#: utils read it env-first, like every other engine-injected value.
SINK_VAR = "RSCHED_USAGE_SINK"

#: the keys a reading may carry, mapped to the usage shape the run's meter folds
#: (`endpoints.usage.TOKEN_KEYS`: a target outside it would be read here and dropped there).
#: Several spellings are accepted because a util has them in hand: the engine's own
#: `Completion.usage` uses `in`/`out`/`cached_in`, an OpenAI-compatible provider answers
#: `prompt_tokens`/`completion_tokens`.
_FIELDS: dict[str, str] = {
    "in": "in", "out": "out",
    "prompt_tokens": "in", "completion_tokens": "out",
    "cached_in": "cached_in", "cache_read": "cached_in", "cache_write": "cache_write",
}


def _reading(row: object) -> dict[str, int]:
    """One sink row as a usage reading — `{}` for anything that is not one.

    A row is a JSON object of token counts. A negative count is DROPPED rather than clamped: it
    cannot be a real reading, and booking it would let a util reduce a run's measured spend.
    """
    if not isinstance(row, dict):
        return {}
    out: dict[str, int] = {}
    for key, target in _FIELDS.items():
        val = row.get(key)
        if isinstance(val, bool) or not isinstance(val, int | float):
            continue
        if val < 0:
            continue
        out[target] = out.get(target, 0) + int(val)
    return out


def run_and_book(ctx: Any, run: Callable[..., tuple[int, str, str]], /,
                 extra_secrets: dict[str, str] | None = None,
                 **kwargs: object) -> tuple[int, str, str]:
    """Run one util through `run` with a spend sink, and BOOK what it bought against `ctx`.

    The call and its accounting are inseparable: a sink nobody collects is worse than none,
    because it reads like the spend is handled, so a caller cannot run one half without the
    other.

    THE SINK TRAVELS AS AN ENGINE-INJECTED ENV VALUE, through `extra_secrets` — the channel
    `RSCHED_API_TOKEN` and `RSCHED_ROUTINE` ride (`exec_env.extra_secrets`), which reaches every
    util unconditionally and under the declared-only gate's own merge. So the util RUNNER needs
    no parameter of its own.

    `ctx.add_usage` is read with `getattr` and FAILS OPEN: this path runs for every util call and
    some callers hand in a CONTEXT STAND-IN carrying only what their own subject needs. An
    unbooked reading costs one call's accounting; an AttributeError here would kill the util call
    itself. That licence covers the RUN's own shape and stops there — a field the server CONFIG
    declares is never hedged, because `ServerConfig` has them all by construction and a hedge
    would answer for a config-shape fault instead of raising it (`exec_env._llm_env`).
    """
    with exchange.folder(ctx.routine.dir, "spend") as shared:
        sink = shared / "usage.jsonl"
        result = run(extra_secrets={**(extra_secrets or {}), SINK_VAR: str(sink)}, **kwargs)
        spent = collect(sink)
    if spent and callable(book := getattr(ctx, "add_usage", None)):
        book(spent)
    return result


def collect(path: Path | str | None) -> dict[str, int]:
    """Every reading in the sink at `path`, folded into one usage dict.

    One JSON object per line (a util may make several model calls in one invocation, and each
    appends its own); a line that is not an object contributes nothing. Never raises.
    """
    if not path:
        return {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return {}
    total: dict[str, int] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        for key, val in _reading(row).items():
            total[key] = total.get(key, 0) + val
    return total
