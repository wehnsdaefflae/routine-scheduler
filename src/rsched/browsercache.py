"""Playwright's shared browser cache as a jailed subprocess sees it: never garbage-collected.

`playwright install` ends by deleting every build under `~/.cache/ms-playwright` that no live
installation references, reading `.links/*` for the package dirs that do — and a link whose
target it cannot read counts as dead. Inside the jail the other environments' package dirs (the
engine image's venv, every other util's uv env) are not mounted, so every link but the caller's
own reads as dead: one jailed install deletes the builds every other browser util launches,
while the download it wanted is refused by the same jail's network policy. So no jailed command
runs the collection; reclaiming old builds is the operator's, outside a jail.
"""

from __future__ import annotations

#: The variable Playwright reads to skip its browser collection.
GC_SWITCH = "PLAYWRIGHT_SKIP_BROWSER_GC"


def with_gc_off(env: dict[str, str]) -> dict[str, str]:
    """`env` with the collection switched off — FORCED, not a default: inside a jail its
    verdict is wrong whatever the caller's environment says, so no value is allowed to win.
    """
    return {**env, GC_SWITCH: "1"}
