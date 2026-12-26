"""WHICH BROWSER the UI suite drives — launch our own (the default) or attach to the sidecar."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

#: The sidecar attach happens once per gate, so it can afford to be patient where a page action
#: cannot: a real wedge still surfaces inside a minute, and a transient hiccup does not discard
#: a half-hour browser suite.
SIDECAR_CONNECT_TIMEOUT_MS = 60_000

#: Hosts whose CDP port has no bearer proxy in front of it.
_LOOPBACK = ("127.0.0.1", "::1", "localhost")

#: The FAST suite's worker ceiling. The release gate runs the suite in the ENGINE container's
#: cgroup, shared with the daemon and every live run, so the bound is that cgroup's memory and not
#: the core count: at six workers a stage held it at its ceiling for minutes, and four cost about
#: a minute of wall clock. tests/support/memgate.py is the other half — the wait for the room.
FAST_WORKERS = 4

#: How many browsers may run at once when each worker launches its own: a Chromium AND a uvicorn
#: AND the test, inside the `uitest` container's 4 GiB. `memgate.NEED_MB["browser"]` is the
#: admission; raise this only with a full-suite peak measured inside that cgroup.
BROWSER_WORKERS = 4

#: The fewest workers a fast selection runs with: one xdist worker is a serial run paying xdist's
#: overhead, and a box with no room for two is what the memory WAIT is for.
MIN_FAST_WORKERS = 2


def fast_workers(cores: int, *, headroom=None) -> int:
    """How many fast workers fit the headroom there IS right now."""
    import memgate

    ceiling = max(MIN_FAST_WORKERS, min(FAST_WORKERS, max(1, cores)))
    have = (headroom or memgate.headroom_mb)()
    if have is None:
        return ceiling
    for count in range(ceiling, MIN_FAST_WORKERS, -1):
        if memgate.fast_need_mb(count) <= have:
            return count
    return min(ceiling, MIN_FAST_WORKERS)


def auto_workers(cores: int, markexpr: str) -> int:
    """What `-n auto` means for THIS suite: one worker fewer than the machine has cores — for
    the fast selection also capped for memory by the headroom there IS; for the browser
    selection `BROWSER_WORKERS`, which the fast suite's per-worker price does not describe
    (its memory is admitted in `uitest`'s own cgroup, by `memgate.NEED_MB["browser"]`).
    """
    if is_browser_selection(markexpr):
        return max(1, min(BROWSER_WORKERS, cores - 1))
    return fast_workers(cores - 1)


def cdp_endpoint() -> str:
    """The browser to ATTACH to, or "" meaning "launch your own"."""
    return os.environ.get("RSCHED_TEST_CDP", "").strip()


def is_browser_selection(markexpr: str) -> bool:
    """Whether the browser directory is in this selection (the default `-m "not ui"` excludes it)."""
    return "not ui" not in (markexpr or "").replace("  ", " ")


def installed_chromium() -> str:
    """The newest Chromium Playwright has downloaded, or ""."""
    root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
                or Path.home() / ".cache" / "ms-playwright")
    builds = sorted(root.glob("chromium*-[0-9]*"), reverse=True) if root.is_dir() else []
    for build in builds:
        for exe in ("chrome-linux64/chrome", "chrome-linux/chrome",
                    "chrome-headless-shell-linux64/chrome-headless-shell"):
            if (candidate := build / exe).exists():
                return str(candidate)
    return ""


def cdp_headers(endpoint: str) -> dict[str, str]:
    """The bearer the SIDECAR's auth proxy requires (deploy/browser-auth-proxy.py)."""
    if (urlsplit(endpoint).hostname or "") in _LOOPBACK:
        return {}
    token = os.environ.get("BROWSER_CDP_TOKEN", "").strip()
    if not token:
        pytest.fail("BROWSER_CDP_TOKEN is required to reach the browser sidecar — its CDP "
                    "port is behind a bearer proxy. Export the same value the compose "
                    "`chrome` service gets (see deploy/DOCKER.md). This refusal is "
                    "configuration, not a flake: it is the same on every attempt.")
    return {"Authorization": f"Bearer {token}"}


def acquire(playwright, how_to_run: str):
    """The suite's browser: launched when no endpoint is named, attached when one is."""
    from playwright.sync_api import Error as PlaywrightError

    endpoint = cdp_endpoint()
    if not endpoint:
        try:
            return playwright.chromium.launch(headless=True)
        except PlaywrightError:
            exe = installed_chromium()
            if not exe:
                pytest.fail("no local browser: `uv run playwright install chromium` — or set "
                            f"RSCHED_TEST_CDP to attach to one instead.\n{how_to_run}")
            return playwright.chromium.launch(headless=True, executable_path=exe)
    try:
        # `headers` only when there ARE some: Playwright refuses an EMPTY mapping, which would
        # then be reported here as a wedged sidecar.
        extra = {"headers": headers} if (headers := cdp_headers(endpoint)) else {}
        return playwright.chromium.connect_over_cdp(
            endpoint, timeout=SIDECAR_CONNECT_TIMEOUT_MS, **extra)
    except PlaywrightError as exc:
        pytest.fail(f"browser sidecar {endpoint} is wedged — it accepts TCP but never attaches "
                    f"over CDP. Restart the compose `chrome` service "
                    f"(docker compose restart chrome). {type(exc).__name__}: {exc}")
