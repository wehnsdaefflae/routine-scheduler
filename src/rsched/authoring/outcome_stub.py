"""The `scripts/outcome.py` a new routine is created with, derived from its outcome contract, so
its first run records a reading and not an error.

The engine keeps a reading only when every declared measure is a number. So the stub reports 0
for a measure its record does not carry: true of a `count` in a routine that has produced
nothing yet, a placeholder for a `level`, and its own docstring and TODO say which is which. It
is stdlib-only, because installing anything would hang a run's last turn.
"""

from __future__ import annotations

import json
from pathlib import Path

from rsched.config.outcome import OutcomeConfig

#: The record the stub counts from, `{<measure id>: <number>}`: a stage writing it feeds the
#: series before anybody edits the script.
RECORD_REL = "state/outcome.json"

#: Filled by `str.replace`, never `%` or `.format`: the template is Python source full of braces.
_TEMPLATE = '''\
"""outcome — the numbers this routine produces for @@PRINCIPAL@@, from its own records.

usage: outcome
       outcome --selftest
tags: outcome
net: none
secrets: none

What this routine exists to produce, as routine.yaml's `outcome:` declares it:
@@TABLE@@
THIS IS A STUB. It was scaffolded when the routine was created, from the `produces` lines it
was created with, so the first run records a READING instead of an outcome error (the engine
runs this script after every run's last turn and keeps only what it printed). It counts from
`@@RECORD@@` — one JSON object of measure ids to numbers — which no stage writes yet.

TODO, one per measure, for whoever makes this real: count each number from the routine's OWN
dated records and delete the line that reads it out of the placeholder file.
@@TODO@@
A measure `@@RECORD@@` does not carry is reported as 0 and named on stderr. For a `count` that
is the truth at birth; for a `level` it is a PLACEHOLDER, not a measurement — the engine
records a reading only when every declared measure is a number, so leaving one out would drop
the whole reading and record an error instead, which is the state this stub exists to end.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECORD = ROOT / "@@RECORD@@"

#: measure id -> what it counts, in the words the routine was created with.
MEASURES = @@MEASURES@@


def read(path: Path) -> dict:
    """The routine's own record — {} when it is absent or unreadable, never an exception: a
    missing record is a routine that has not produced yet, not a failed measurement.
    """
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def measure(record: dict, log=None) -> dict:
    """One number per declared measure, in declaration order."""
    out: dict = {}
    for mid in MEASURES:
        value = record.get(mid)
        if isinstance(value, bool) or not isinstance(value, int | float):
            if value is not None and log:
                print(f"{mid}: {value!r} is not a number — reported as 0", file=log)
            out[mid] = 0
        else:
            out[mid] = value
    return out


def selftest() -> int:
    first = next(iter(MEASURES))
    assert set(measure({})) == set(MEASURES), measure({})
    assert all(v == 0 for v in measure({}).values()), measure({})
    assert measure({first: 4})[first] == 4
    assert measure({first: 1.5})[first] == 1.5
    assert measure({first: "lots"})[first] == 0       # a word is never coerced into the series
    assert measure({first: True})[first] == 0         # nor is a bool, which int() would take
    print("selftest ok")
    return 0


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    print(json.dumps(measure(read(RECORD), log=sys.stderr)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _oneline(text: str) -> str:
    """The person's own words on one line, otherwise as written."""
    return " ".join(str(text).split())


def _prose(text: str) -> str:
    """One line of the person's words, safe inside the generated file's docstring: an unescaped
    backslash would be a SyntaxWarning at import, and a triple quote would end the docstring.
    """
    return _oneline(text).replace("\\", "\\\\").replace('"""', "'''")


def _table(cfg: OutcomeConfig) -> str:
    """The declared measures as the stub's docstring lists them."""
    width = max(len(m.id) for m in cfg.measures)
    return "".join(f"  {m.id.ljust(width)}  {m.kind}, {m.better} is better — "
                   f"{_prose(m.label)}\n" for m in cfg.measures)


def _todo(cfg: OutcomeConfig) -> str:
    """The TODO block: what a real measurement of each number would read."""
    return "".join(f"  - `{m.id}`: {_prose(m.label)} — count it from the records this routine "
                   f"keeps, not from `{RECORD_REL}`.\n" for m in cfg.measures)


def render(cfg: OutcomeConfig) -> str:
    """The stub's source for the contract `cfg`, ready to write as `scripts/outcome.py`."""
    # `_oneline`, not `_prose`: a JSON literal escapes itself
    measures = {m.id: _oneline(m.label) for m in cfg.measures}
    return (_TEMPLATE
            .replace("@@PRINCIPAL@@", _prose(cfg.principal))
            .replace("@@TABLE@@", _table(cfg))
            .replace("@@TODO@@", _todo(cfg))
            .replace("@@MEASURES@@", json.dumps(measures, ensure_ascii=False, indent=4))
            .replace("@@RECORD@@", RECORD_REL))


def write(routine_dir: Path, cfg: OutcomeConfig) -> Path:
    """Write the stub into a freshly scaffolded routine and return its path."""
    path = routine_dir / "scripts" / "outcome.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(cfg), encoding="utf-8")
    return path
