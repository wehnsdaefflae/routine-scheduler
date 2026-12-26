"""A Dockerfile read as Docker's own parser reads it, for the tests that hold the deployment's images
without a Docker daemon."""

from __future__ import annotations

from pathlib import Path


def instructions(path: Path) -> list[tuple[str, str]]:
    """(KEYWORD, arguments) per instruction, the way Docker's parser reads them: comment lines are
    dropped — even inside a continued RUN, which these files use — and `\\` continuations joined."""
    found: list[tuple[str, str]] = []
    pending = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        keyword, _, args = (pending + line).partition(" ")
        found.append((keyword.upper(), args.strip()))
        pending = ""
    return found


def stages_of(path: Path) -> list[dict]:
    """Each build stage: what its FROM names, the stage's own name, and its instructions."""
    stages: list[dict] = []
    for keyword, args in instructions(path):
        if keyword == "FROM":
            words = [w for w in args.split() if not w.startswith("--")]   # --platform=…
            named = len(words) == 3 and words[1].upper() == "AS"
            stages.append({"ref": words[0], "name": words[2].lower() if named else None,
                           "body": []})
        elif stages:        # an ARG before the first FROM belongs to no stage
            stages[-1]["body"].append((keyword, args))
    return stages
