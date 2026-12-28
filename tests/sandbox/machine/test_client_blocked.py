"""The line a command's own output ends with when the machine's network rule kept something from it."""

from __future__ import annotations

import base64

import pytest

from rsched.sandbox.machine import client


class _Frames:
    """A connection on which these frames arrive."""

    def __init__(self, *frames: dict) -> None:
        self._frames = iter(frames)

    def next(self) -> dict | None:
        return next(self._frames, None)


@pytest.mark.parametrize(("targets", "said"), [
    (["pypi.org", "203.0.113.9 (tcp 443)"], "blocked: pypi.org, 203.0.113.9 (tcp 443). Only"),
    ([f"h{i}.example" for i in range(12)], "h9.example and 2 more. Only the operator")])
def test_the_run_is_told_what_was_blocked_on_a_line_of_its_own(capfd, targets, said):
    code = client._relay(_Frames({"started": True},
                                 {"stderr": base64.b64encode(b"no newline").decode()},
                                 {"blocked": targets}, {"exit": {"code": 7, "signal": None}}))
    out, err = capfd.readouterr()
    assert (code, out) == (7, "")
    assert err.startswith("no newline\n[machine] The network rule") and said in err
