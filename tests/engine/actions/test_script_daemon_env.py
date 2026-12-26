"""A script that DECLARES a credential held only by the daemon's environment receives it, as a util
declaring it does; one that declares none, and one the user declined it for, do not."""

from __future__ import annotations

import sys

import pytest

from helpers import routine_yaml, server_for, transcript_events
from rsched.core.paths import atomic_write_yaml
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish

VAR, VALUE = "BROWSER_CDP_TOKEN", "daemon-only-credential"
PROBE = (f"\nimport os\nvalue = os.environ.get('{VAR}', '')\n"
         "print('length', len(value))\nprint('value', value)\n")


@pytest.mark.parametrize(("declares", "grants", "length"), [
    (VAR, {}, len(VALUE)),
    ("(none)", {}, 0),
    (VAR, {f"secret:{VAR}": False}, 0)])
def test_only_a_declaration_brings_a_script_the_daemons_credential(
        make_routine, scripted, monkeypatch, declares, grants, length):
    monkeypatch.setenv(VAR, VALUE)
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    d = make_routine(slug="daemonenv")
    atomic_write_yaml(d / "routine.yaml", {**routine_yaml(d), "grants": grants})
    (d / "scripts").mkdir(exist_ok=True)
    (d / "scripts" / "probe.py").write_text(
        f'"""probe — fixture.\n\nusage: probe\nnet: none\nsecrets: {declares}\n"""{PROBE}',
        encoding="utf-8")
    (d / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    (d / ".venv" / "bin" / "python").symlink_to(sys.executable)
    scripted([{"say": "run it", "kind": "script", "name": "probe", "args": []}, finish()])
    _status, run_dir = run_routine(d, server_for(d), run_ts="20260708-070000")
    obs = next(e["payload"] for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get("kind") == "script")
    assert f"length {length}\n" in obs["stdout"], obs
    assert VALUE not in obs["stdout"]        # what was injected is redacted from the capture
