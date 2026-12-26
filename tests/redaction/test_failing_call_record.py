"""A call that fails says why without the credential it was given: nothing a run leaves on disk or
sends to its model holds the value, however the program spilled it."""

from __future__ import annotations

import logging
import sys

from helpers import transcript_events
from rsched.secrets import store as secrets
from scripted_endpoint import finish
from scripted_run import run_scripted

NAME, VALUE = "MAIL_PASSWORD", "synthetic-9f2e41c7ab"

#: Prints the value on both streams, across a pipe-sized write, and dies with it in the message.
SPILLS = f'''"""spill — fixture.

usage: spill
net: none
secrets: {NAME}
"""
import os
import sys
value = os.environ["{NAME}"]
print("login with", value)
print("x" * 4090 + value, flush=True)
print("refused:", value, file=sys.stderr)
raise RuntimeError(f"the server refused {{value}}")
'''


def test_no_file_and_no_prompt_holds_the_value_a_failing_script_spilled(
        make_routine, scripted, caplog):
    caplog.set_level(logging.DEBUG)
    secrets.set_routine_secret("spiller", NAME, VALUE)
    store = secrets.scoped_path("spiller")

    def install(d):
        (d / "scripts").mkdir(exist_ok=True)
        (d / "scripts" / "spill.py").write_text(SPILLS, encoding="utf-8")
        (d / ".venv" / "bin").mkdir(parents=True)
        (d / ".venv" / "bin" / "python").symlink_to(sys.executable)
        return d

    d, ep, _status, run_dir, _events = run_scripted(
        lambda **kw: install(make_routine(**kw)), scripted,
        [{"say": "log in", "kind": "script", "name": "spill", "args": []}, finish()],
        slug="spiller")
    [seen] = [e["payload"] for e in transcript_events(run_dir)
              if e["type"] == "observation" and e["payload"].get("kind") == "script"]
    assert seen["exit"] == 1 and "RuntimeError" in seen["stderr"], seen
    marker = f"[secret {NAME} redacted]"
    assert seen["stdout"].count(marker) == 2 and seen["stderr"].count(marker) == 2
    holding = [p for p in d.parent.parent.rglob("*") if p.is_file() and not p.is_symlink()
               and p != store and VALUE.encode() in p.read_bytes()]
    assert holding == []
    assert VALUE not in str([c["messages"] for c in ep.calls]) and VALUE not in caplog.text
