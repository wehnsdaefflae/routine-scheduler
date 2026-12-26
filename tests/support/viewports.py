"""Phone and wide viewports, the navigation the phone layout draws, and a token long enough to
overflow a narrow row — the mobile-layout browser tests' shared measures."""

from __future__ import annotations

#: Every destination the rail is OFFERING: an anchor may ship `hidden` until what it opens is
#: configured, and counting it would measure the markup instead of the phone.
NAV = ".topbar nav a[data-nav]:not([hidden])"

PHONE = {"width": 390, "height": 780}
WIDE = {"width": 1400, "height": 900}

#: A token with NO break opportunity inside it — a commit sha, a run id, a base64 blob. It has to
#: be this shape: Chrome breaks a path after its `/`, so a long path passes over a broken page.
LONG_TOKEN = "a9f3c1e0b7d4568291acde3f0b1729d5e8c4a6b3f9012d7e5c8a1b4f6039e2d7c5a8b1f4"
