"""A rule's action that was refused something is no refusal of the run's own calls."""

from __future__ import annotations

import json

from rsched.readmodels.claims import audit
from rsched.runs.transcript import PERFORMED

REFUSED = {"kind": "script", "name": "check", "exit": 0, "declined_secrets": 1}


def _rejections(run_dir, payload) -> list[dict]:
    run_dir.mkdir()
    (run_dir / "transcript.jsonl").write_text(
        json.dumps({"type": "observation", "turn": 1, "payload": payload}) + "\n",
        encoding="utf-8")
    return audit.audit(run_dir)["rejections"]


def test_only_what_the_runs_own_call_was_refused_is_listed(tmp_path):
    mark = {PERFORMED: {"by": "r/a", "point": "post-action", "action": "script:check", "line": "l"}}
    assert _rejections(tmp_path / "own", REFUSED)
    assert _rejections(tmp_path / "rules", {**REFUSED, **mark}) == []
