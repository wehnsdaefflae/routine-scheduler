"""The checks every settings route shares, each answering a bad request before anything is
written: the entry a route names exists, and the values it was sent are ones the loader takes.
"""

from __future__ import annotations

from collections.abc import Mapping

from fastapi import HTTPException
from pydantic import ValidationError

from rsched.config.lenient import ConfigModel, problem_lines


def found[T](catalog: Mapping[str, T], name: str, what: str) -> T:
    """The entry called `name`, or a 404 saying there is no such `what`."""
    if name not in catalog:
        raise HTTPException(404, f"no {what} {name!r}")
    return catalog[name]


def require_loadable(model: type[ConfigModel], values: dict) -> None:
    """A 400 naming every value the config model itself refuses. The loader's own model is the
    judge, so a restart can never refuse what a route saved, and no bound is restated here.
    """
    try:
        model.model_validate(values)
    except ValidationError as exc:
        raise HTTPException(400, "; ".join(problem_lines(exc))) from exc
