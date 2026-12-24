"""tuning.yaml — a routine's machine-tunable behaviour parameters, read and written.

Apart from routine.yaml because the two files have different owners: routine.yaml is the
user's sealed authority config, tuning.yaml is recipe-classed, so a meta routine may edit it
on measured evidence. Its vocabulary is `base.TUNING_KEYS`; neither the reader nor the writer
lets any other key through.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from rsched.core.paths import atomic_write_yaml, read_yaml

from .base import DELIBERATION_LEVELS, TUNING_KEYS

TUNING_FILE = "tuning.yaml"


def load_tuning(routine_dir: Path) -> tuple[dict, list[str]]:
    """(values, problems) of <dir>/tuning.yaml; an absent file is all defaults. An unknown
    key or an unusable value is reported and dropped, never applied.
    """
    path = routine_dir / TUNING_FILE
    if not path.is_file():
        return {}, []
    try:
        raw = read_yaml(path, {})
    except (OSError, yaml.YAMLError) as exc:
        return {}, [f"tuning.yaml: {exc}"]
    if not isinstance(raw, dict):
        return {}, ["tuning.yaml: expected a mapping at top level"]
    problems: list[str] = []
    out: dict = {}
    level = raw.pop("deliberation", None)
    if level is not None:
        if level in DELIBERATION_LEVELS:
            out["deliberation"] = level
        else:
            problems.append(f"tuning.yaml deliberation: unknown level {level!r} "
                            f"(expected one of {DELIBERATION_LEVELS})")
    # every other key is a turn count: the ladder's interval and a rung's own turn cap
    for key in [k for k in TUNING_KEYS if k != "deliberation"]:
        value = raw.pop(key, None)
        if value is None:
            continue
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            out[key] = value
        else:
            problems.append(f"tuning.yaml {key}: expected a whole number above zero, "
                            f"got {value!r}")
    problems += [f"tuning.yaml {key}: unknown tuning key" for key in raw]
    return out, problems


def write_tuning(routine_dir: Path, updates: dict) -> list[str]:
    """Merge `updates` into tuning.yaml (atomic); returns the keys it DROPPED as unknown.
    Callers validate the values.

    A value of None REMOVES its key: absence is the one spelling of a derived default (a
    rung's turn cap is worked out from the interval), so clearing a control has to produce it.
    The result is held to `TUNING_KEYS`, so this writer never leaves a file the next load
    reports; a dropped key is returned, so the caller can say what it repaired.
    """
    path = routine_dir / TUNING_FILE
    try:
        raw = read_yaml(path, {})
    except (OSError, yaml.YAMLError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    for key, val in updates.items():
        if val is None:
            raw.pop(key, None)
        else:
            raw[key] = val
    dropped = sorted(set(raw) - set(TUNING_KEYS))
    atomic_write_yaml(path, {k: v for k, v in raw.items() if k in TUNING_KEYS})
    return dropped
