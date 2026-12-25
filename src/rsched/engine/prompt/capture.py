"""The always-on prompt's SECTION TEXTS, written once per leg — so the whole prompt can be read.

`history` and `observations` are already on disk in the transcript; this records the rest for
the console. Re-composing at read time is no alternative: building the digest has side effects.
The bounds are the contract: ONCE at boot, never per turn (the always-on prompt is re-sent
verbatim); in the run dir, under the run's own retention; reading the composer's tuples and
returning nothing the prompt path consumes; and never read back by the engine, which
re-composes on resume — so a resumed leg OVERWRITES it with the prompt it actually sends.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

#: Where the capture lands, beside `transcript.jsonl` in the run dir.
FILE = "prompt-sections.json"

#: What one section's text is cut to — far above every real section, a bound only against a
#: pathological instruction or digest.
SECTION_MAX = 128 * 1024


def path(run_dir: Path) -> Path:
    """The capture's path for a run."""
    return Path(run_dir) / FILE


def write(run_dir: Path, sections: list[tuple[str, str]]) -> None:
    """Record the always-on sections' TEXT for this leg. Never raises.

    `sections` is the composer's own `(name, text)` list, in prompt order — the same value
    `segments.of_sections` measures. Best-effort: a capture that cannot be written never stops a
    run starting, and the view says "not recorded".
    """
    try:
        rows = [{"name": str(name), "chars": len(text), "truncated": len(text) > SECTION_MAX,
                 "text": text[:SECTION_MAX]} for name, text in sections]
        payload = {"sections": rows}
        target = path(run_dir)
        # A rename, so a reader never sees half a capture — by hand because `paths.atomic_write`
        # would create a run dir that is not there.
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)
    except (OSError, TypeError, ValueError):
        log.warning("prompt-capture: the section texts could not be recorded", exc_info=True)


def read(run_dir: Path) -> dict[str, dict]:
    """`{name: {chars, truncated, text}}` for a run, or `{}` when nothing was captured.

    The reader's job on `{}` is to say so, never to imply the sections were empty.
    """
    try:
        raw = json.loads(path(run_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = raw.get("sections") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return {}
    out: dict[str, dict] = {}
    for row in rows:
        if isinstance(row, dict) and (name := str(row.get("name") or "")):
            out[name] = {"chars": int(row.get("chars") or 0),
                         "truncated": bool(row.get("truncated")),
                         "text": str(row.get("text") or "")}
    return out
