"""Reading a table of routes, `{package: {kind: "METHOD /path" lines}}`: its rows, the routes a web
package really defines, and one empty request to each row under a credential."""

from __future__ import annotations

import importlib
import pkgutil

from fastapi import APIRouter

ROUTINE_TOKEN = "routine-tok"

Table = dict[str, dict[str, str]]


def route_rows(table: Table, *kinds: str, package: str = "") -> list[tuple[str, str]]:
    """The (method, path) rows of these kinds, of one package or of all."""
    return [(method, path) for name, blocks in table.items() if package in ("", name)
            for kind in kinds for method, path in
            (line.split() for line in blocks.get(kind, "").splitlines() if line.strip())]


def defined_routes(package: str) -> set[tuple[str, str]]:
    """Every (method, path) a module of `package` defines, mounted or not, without its prefix."""
    root = importlib.import_module(f"rsched.web.{package}")
    names = [f"{root.__name__}.{m.name}" for m in pkgutil.iter_modules(root.__path__)]
    return {(method, route.path)
            for name in names
            for router in vars(importlib.import_module(name)).values()
            if isinstance(router, APIRouter)
            for route in router.routes
            if getattr(getattr(route, "endpoint", None), "__module__", "") == name
            for method in getattr(route, "methods", ["WS"])}


def ask_routes(client, rows: list[tuple[str, str]], *, token: str = "",
               name: str = "ghost") -> dict:
    """{row: response} of each row, each `{param}` filled with `name`; nothing is called `ghost`. A
    body is sent only where the method takes one, and it is empty: authority is settled before it
    is read."""
    out = {}
    for method, path in rows:
        url = "/".join(name if part.startswith("{") else part for part in path.split("/"))
        out[f"{method} {path}"] = client.request(
            method, url, json=None if method in ("GET", "DELETE") else {},
            headers={"Authorization": f"Bearer {token}"} if token else {})
    return out
