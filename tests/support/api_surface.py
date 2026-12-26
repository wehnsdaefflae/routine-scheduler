"""The recorded shape of `rsched.api` — every name, its signature, fields or type — and the
`--update` that records a deliberate change.

    python tests/support/api_surface.py --update

A name that is GONE, or one whose shape changed, breaks scripts nobody in this repository can see:
record it only together with a new major `API_VERSION`. A new name takes a new minor.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import sys
from pathlib import Path
from types import ModuleType

from pydantic import BaseModel

RECORD = Path(__file__).resolve().parents[1] / "api" / "surface.json"


def shape(value: object) -> str | list[str]:
    """A function's signature, a class's field names, or a constant's type."""
    if inspect.isclass(value):
        if issubclass(value, BaseModel):
            return sorted(value.model_fields)
        return [field.name for field in dataclasses.fields(value)]
    if callable(value):
        return str(inspect.signature(value))
    return type(value).__name__


def surface(api: ModuleType) -> dict:
    """The surface as recorded: the version and each name's shape."""
    return {"version": api.API_VERSION,
            "names": {name: shape(getattr(api, name)) for name in sorted(api.__all__)}}


def recorded() -> dict:
    return json.loads(RECORD.read_text(encoding="utf-8"))


def breaks(old: dict, new: dict) -> list[str]:
    """What a script written against `old` would trip over in `new`: a name that is gone, a
    constant or signature that changed, a field that a class lost. Growth is no break.
    """
    found = []
    for name, was in old["names"].items():
        now = new["names"].get(name)
        if now is None:
            found.append(f"{name} is gone")
        elif isinstance(was, list) and isinstance(now, list):
            found += [f"{name}.{field} is gone" for field in was if field not in now]
        elif was != now:
            found.append(f"{name} was {was}, is {now}")
    return found


def refusal(old: dict, new: dict) -> str:
    """Why `new` may not be recorded over `old`, or ""."""
    was, now = ([int(n) for n in s["version"].split(".")] for s in (old, new))
    broken = breaks(old, new)
    if broken and now[0] <= was[0]:
        return f"needs a new major API_VERSION: {'; '.join(broken)}"
    if set(new["names"]) - set(old["names"]) and now <= was:
        return "a new name needs a new minor API_VERSION"
    return ""


def main() -> int:
    from rsched import api

    if sys.argv[1:] != ["--update"]:
        sys.stderr.write(f"{__doc__}\n")
        return 2
    new = surface(api)
    if RECORD.exists() and (why := refusal(recorded(), new)):
        sys.stderr.write(f"refused: {why}\n")
        return 1
    RECORD.write_text(json.dumps(new, indent=1) + "\n", encoding="utf-8")
    sys.stdout.write(f"{RECORD.name}: {len(new['names'])} names at {new['version']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
