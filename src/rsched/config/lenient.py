"""Lenient loading: the pydantic base both config files' models share, the YAML-friendly
field types, and the validator that degrades per key.

A config file never fails as a whole over one bad value: each invalid key or list item is
reported as a `<where>: <what>` problem line and dropped, so the rest loads on its defaults.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError

from rsched.core.paths import expand


def _home_path(v: object) -> object:
    """A path string with `~` and $VARS expanded. `~name` for an account that does not exist
    makes pathlib raise RuntimeError, which pydantic passes through instead of reporting, so
    it becomes the ValueError every other bad value is.
    """
    if not isinstance(v, str):
        return v
    try:
        return expand(v)
    except RuntimeError as exc:
        raise ValueError(f"cannot expand {v!r} ({exc})") from exc


#: A string field whose bare `key:` (YAML null) reads as the empty string.
BlankableStr = Annotated[str, BeforeValidator(lambda v: "" if v is None else v)]
#: A path field that expands `~` and $VARS.
HomePath = Annotated[Path, BeforeValidator(_home_path)]


#: Put on a vocabulary that has the word `off`: YAML reads a bare `off` as the boolean false, which
#: would be refused and replaced by a default that is often the opposite of off. Only false is
#: taken — a bare `on` names no word of any such vocabulary.
BareOff = BeforeValidator(lambda v: "off" if v is False else v)


class ConfigModel(BaseModel):
    """The base of every lenient config model: an unknown key is ignored (the loaders report
    it), and an aliased field also loads by its own name, so a `model_dump` handed to another
    process round-trips.
    """

    model_config = ConfigDict(extra="ignore", validate_by_name=True,
                              coerce_numbers_to_str=True)


def _drop(data: dict, loc: tuple) -> None:
    """Remove what an error location names from the raw input: a key from its mapping or an
    item from its list. Where the location runs on past the raw value (a union member's tag),
    the value itself goes.
    """
    parent: dict | list | None = None
    key: Any = None
    node: Any = data
    for step in loc:
        if not isinstance(node, (dict, list)):
            break
        try:
            node, parent, key = node[step], node, step
        except (KeyError, IndexError, TypeError):   # not there, or a tag past the raw value
            break
    if isinstance(parent, dict):
        parent.pop(key, None)
    elif isinstance(parent, list):
        del parent[key]


def problem_lines(exc: ValidationError, prefix: tuple[str, ...] = ()) -> list[str]:
    """One `<where>: <what>` line per validation error — the shape of every loader problem.
    A message that already names its own place is not prefixed with it a second time.
    """
    out: list[str] = []
    for err in exc.errors():
        where = ".".join(str(p) for p in (*prefix, *err["loc"])) or "(root)"
        msg = err["msg"].removeprefix("Value error, ")
        out.append(msg if msg.startswith(where) else f"{where}: {msg}")
    return out


def validate_lenient[M: ConfigModel](model: type[M], data: dict,
                                     problems: list[str]) -> M | None:
    """`model_validate` that degrades per key: every invalid key or list item is reported into
    `problems` and dropped (its parent, when a required subfield is missing), then the rest is
    validated again. None when nothing loadable is left. Works on its own copy of `data`.
    """
    data = copy.deepcopy(data)
    for round_no in range(4):
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            if round_no == 0:  # later rounds only see errors derived from a drop
                problems.extend(problem_lines(exc))
            # last first: pydantic reports a list's items in order, so dropping from the end
            # keeps the indexes of the errors still to drop in that list valid
            for err in reversed(exc.errors()):
                loc = err["loc"][:-1] if err["type"] == "missing" else err["loc"]
                if not loc:
                    return None
                _drop(data, loc)
    return None
