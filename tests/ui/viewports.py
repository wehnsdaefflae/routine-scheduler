"""Phone and wide viewports, the navigation the phone layout draws, and a token long enough to
overflow a narrow row — the mobile-layout browser tests' shared measures."""

from __future__ import annotations

#: Every destination the rail is OFFERING. `:not([hidden])` is load-bearing, not tidiness:
#: 0.359.0 added a ninth anchor, `data-nav="browser"`, which ships `hidden` and is revealed
#: only when a shared browser is configured. A bare `a[data-nav]` counts it anyway, so this
#: file went red on main the day that feature landed — the count assertion was measuring the
#: markup rather than what the phone actually offers.
NAV = ".topbar nav a[data-nav]:not([hidden])"


PHONE = {"width": 390, "height": 780}
WIDE = {"width": 1400, "height": 900}


#: A token with NO break opportunity inside it — a commit sha, a run id, a base64 blob. It has to
#: be this shape: Chrome breaks a path after its `/` (UAX #14), so a long path does NOT reproduce
#: the bug and a guard written with one passes over a broken page.
LONG_TOKEN = "a9f3c1e0b7d4568291acde3f0b1729d5e8c4a6b3f9012d7e5c8a1b4f6039e2d7c5a8b1f4"
