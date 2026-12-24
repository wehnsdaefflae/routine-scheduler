"""write_util's refusals say what refused them (F1023): an unreadable `path` is not a selftest
verdict, and an engine refusal is not the user declining — each names its own cause and fix."""

from __future__ import annotations

from pathlib import Path

import pytest

from rsched.core.paths import resolve_rel
from rsched.engine.observations.observations import format_observation


def test_a_path_outside_the_readable_roots_is_named_not_reported_as_a_failed_selftest(tmp_path):
    with pytest.raises(PermissionError) as exc:
        resolve_rel(tmp_path / "routine", "/elsewhere/doc_main.py", [tmp_path / "work"])
    text = format_observation({"kind": "write_util", "name": "doc", "read_failed": True,
                               "reason": str(exc.value)})
    assert "selftest FAILED" not in text
    assert "could not be read" in text and "/elsewhere/doc_main.py" in text
    assert "outside the allowed roots" in text, "the refusal's own reason must reach the run"
    assert "own directory" in text and "`content`" in text, "and the way through"


def test_an_engine_refusal_is_not_worded_as_the_user_declining():
    reason = "sub-workflows cannot create/revise utils — use existing ones"
    text = format_observation({"kind": "write_util", "name": "doc", "declined": True,
                               "reason": reason})
    assert "REFUSED" in text and reason in text
    assert "by the user" not in text
    user = format_observation({"kind": "write_util", "name": "doc", "declined": True})
    assert "DECLINED by the user" in user


def test_the_path_form_still_reads_a_file_inside_the_routine(tmp_path: Path):
    routine = tmp_path / "routine"
    (routine / "state").mkdir(parents=True)
    (routine / "state" / "u.py").write_text("print(1)\n", encoding="utf-8")
    assert resolve_rel(routine, "state/u.py").read_text(encoding="utf-8") == "print(1)\n"
