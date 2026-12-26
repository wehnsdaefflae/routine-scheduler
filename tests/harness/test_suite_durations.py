"""The suite's own pytest options in pyproject.toml: every run names its slow tail and its reruns,
leaves the browser suite out, and turns every warning into an error — each one a report nobody
would miss if it silently stopped."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def _options() -> dict:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]


def _value_after(flag: str) -> str:
    opts = _options()["addopts"]
    return opts[opts.index(flag) + 1]


def test_every_run_names_its_slowest_items_and_not_the_whole_body():
    """25 rows cover one slow FILE's parametrized cases. pytest's own floor of 5 ms would list
    hundreds of ordinary unit tests and bury the two that matter; one second separates the tail
    from the body, and "well under a minute" is the expectation the list measures against."""
    assert int(_value_after("--durations")) >= 25
    assert float(_value_after("--durations-min")) >= 1.0
    assert "well under a minute" in PYPROJECT.read_text(encoding="utf-8")


def test_a_rerun_is_named_and_the_browser_suite_is_left_out():
    """Without `-rR` an absorbed flake is only COUNTED, and its test cannot be named; `not ui`
    keeps the default run at minutes, and the end of every run says what it skipped."""
    assert "-rR" in _options()["addopts"]
    assert _value_after("-m") == "not ui"


def test_only_the_builders_are_importable_from_tests():
    """With `tests` itself on the path a test could import the root conftest as a module, and
    run its import-time wiring a second time under another name."""
    assert _options()["pythonpath"] == ["tests/support"]


@pytest.mark.parametrize("entry", _options()["filterwarnings"][1:])
def test_a_warning_waiver_names_the_message_it_forgives(entry):
    """`error` is what makes drift surface. A waiver worded to a whole CATEGORY would also
    forgive this repository's own code acquiring that warning."""
    assert _options()["filterwarnings"][0] == "error"
    action, _, rest = entry.partition(":")
    assert action == "ignore"
    assert rest.split(":")[0].strip(), f"it silences a whole category: {entry}"
