"""A pattern's `CHECKS` — the stage exit checks a routine built from it is BORN with.

`engine/finish/exitchecks.py` answers a stage module's `outputs:` frontmatter at every finish,
without a model call. A routine generated from a pattern used to be born with none, so the layer
stayed inert until someone hand-added a block. A pattern may now declare them:

    CHECKS = [
        {"path": "state/gate.json", "check": "written_this_run"},
        {"path": "state/gate.json", "check": "state", "key": "scanned", "equals": "today"},
    ]

Each path is PINNED through decomposition (the generated recipe must keep it literally, or the
build falls back to the verbatim pattern), and each check lands on the generated stage whose
OUTLINE says it produces that path. The pattern cannot name the stages — decomposition names
them for the task — so the outline's own `outputs` line is the deterministic join.

Two kinds only. A `script` check names a routine's own script, and a routine has none at
birth, so a pattern declaring one would be born with a check that can never run.
"""

from __future__ import annotations

from pathlib import PurePosixPath

import frontmatter

#: The check kinds a pattern may declare — `exitchecks.KINDS` less `script` (see above).
KINDS = ("written_this_run", "state")

_KEYS = {"written_this_run": {"path", "check", "binding"},
         "state": {"path", "check", "key", "equals", "binding"}}


def problems(checks: object, filename: str) -> list[str]:
    """Why this `CHECKS` literal could not be carried into a routine — one line per defect."""
    if checks is None:
        return []
    if not isinstance(checks, list):
        return [f"{filename}: CHECKS must be a list of check mappings"]
    out: list[str] = []
    for i, check in enumerate(checks, 1):
        where = f"{filename}: CHECKS[{i}]"
        if not isinstance(check, dict):
            out.append(f"{where} is not a mapping")
            continue
        kind = check.get("check")
        if kind not in KINDS:
            out.append(f"{where}: check {kind!r} is not one of {', '.join(KINDS)}")
            continue
        if stray := sorted(set(check) - _KEYS[kind]):
            out.append(f"{where}: a {kind} check has no {', '.join(stray)}")
        path = check.get("path")
        if not isinstance(path, str) or not _relative(path):
            out.append(f"{where}: path must be a relative path inside the routine "
                       f"(got {path!r})")
        if kind == "state" and not str(check.get("key") or "").strip():
            out.append(f"{where}: a state check names the `key` it reads")
        if "binding" in check and not isinstance(check["binding"], bool):
            out.append(f"{where}: binding is true or false")
    return out


def _relative(path: str) -> bool:
    p = PurePosixPath(path)
    return bool(path.strip()) and not p.is_absolute() and ".." not in p.parts


def paths(checks: object) -> list[str]:
    """The paths a valid `CHECKS` literal names, in order, once each — the pins it adds."""
    if not isinstance(checks, list):
        return []
    seen: list[str] = []
    for check in checks:
        path = check.get("path") if isinstance(check, dict) else None
        if isinstance(path, str) and path not in seen:
            seen.append(path)
    return seen


def attach(stages: dict[str, str], outline: list[dict], checks: list[dict]) -> dict[str, str]:
    """`stages` with each check placed in the `outputs:` frontmatter of the stage whose outline
    names its path among what it produces. A check no stage claims is left out rather than
    guessed onto one: a wrong stage would refute a `met` it has nothing to do with.
    """
    placed: dict[str, list[dict]] = {}
    for check in checks:
        for row in outline:
            if check["path"] in str(row.get("outputs") or "") and row["name"] in stages:
                placed.setdefault(row["name"], []).append(dict(check))
    out = dict(stages)
    for name, declared in placed.items():
        post = frontmatter.loads(out[name].strip())          # keeps any frontmatter it had
        had = post.metadata.get("outputs")
        post.metadata["outputs"] = [*(had if isinstance(had, list) else []), *declared]
        out[name] = frontmatter.dumps(post, sort_keys=False) + "\n"
    return out
