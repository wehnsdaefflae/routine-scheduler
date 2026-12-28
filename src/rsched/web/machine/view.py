"""The console's picture of the machine: the broker's own state, joined with which routines and
conversations have a screen in it or run their commands there.

The two are read apart and neither hides the other. With no answer from the broker the state is
`unknown`, with the reason, and every row is still listed: a machine nobody can ask must not look
like one nobody uses.
"""

from __future__ import annotations

from typing import Any

from rsched.config import ServerConfig
from rsched.runs import registry
from rsched.web.screens.screen import MACHINE, SCREEN_TOKEN

from .broker import User
from .owners import owner_of

#: The permission that gives a routine a screen of its own.
SCREEN_PERMISSION = "desktop-sessions"
UNKNOWN = "unknown"
#: What is copied from the broker's state as it is; null where it did not answer.
_FACTS = ("since", "booted_at", "idle_since", "memory_mb", "last_suspend")


def configured(server: ServerConfig) -> dict[str, dict]:
    """Every routine and conversation set to use the machine, by its user's name there."""
    rows = {}
    for home, folder in (("routines", server.routines_home),
                         ("conversations", server.conversations_home)):
        for info in registry.scan(server, folder).values():
            has_screen = SCREEN_PERMISSION in (info.cfg.permissions or [])
            if not has_screen and info.cfg.isolation != "vm":
                continue
            active = info.active_run
            rows[f"{home}/{info.cfg.dir.name}"] = {
                "has_screen": has_screen, "isolation": info.cfg.isolation,
                "run": active.run_id if active else ""}
    return rows


def picture(server: ServerConfig, state: dict | None, error: str = "") -> dict:
    """The whole view. `state` is the broker's answer, None with the `error` when there is none."""
    known = state or {}
    needed = [_need(server, need) for need in _dicts(known.get("needed_by"))]
    return {
        "state": str(known.get("state") or UNKNOWN), "error": error,
        **{name: known.get(name) for name in _FACTS},
        "network": _network(server, known.get("network")),
        "last_error": str(known.get("last_error") or ""),
        "settings_error": str(known.get("settings_error") or ""),
        "needed_by": needed,
        # the page a screen is relayed from; without one a screen can be listed and not shown
        "viewable": bool(MACHINE.configured(server)),
        "users": _users(server, _dicts(known.get("users")), needed)}


def _dicts(value: Any) -> list[dict]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _network(server: ServerConfig, network: Any) -> dict | None:
    """The network rule in force, with whose each blocked attempt was."""
    if not isinstance(network, dict):
        return None
    rows = []
    for row in _dicts(network.get("blocked")):
        user = User.named(str(row.get("user") or ""))
        rows.append({**row, "owner": owner_of(server, user.home, user.slug)})
    return {**network, "blocked": rows}


def _need(server: ServerConfig, need: dict) -> dict:
    """One lease, with whose it is."""
    user = User.named(str(need.get("user") or ""))
    return {"kind": str(need.get("kind") or ""), "user": str(user),
            "owner": owner_of(server, user.home, user.slug),
            "run_id": str(need.get("run_id") or ""), "since": need.get("since"),
            "waiting": bool(need.get("waiting"))}


def _users(server: ServerConfig, reported: list[dict], needed: list[dict]) -> list[dict]:
    """One row per user: those set to use the machine, and whoever is in it all the same, such as
    one whose permission was withdrawn while its run goes on. The working ones first.
    """
    settings = configured(server)
    there = {str(row.get("user") or ""): row for row in reported}
    inside = {name for name, row in there.items() if row.get("logged_in") or row.get("screen")}
    at_work = {need["user"] for need in needed if need["kind"] in ("run", "call")}
    rows = [_user(server, name, settings.get(name), there.get(name), working=name in at_work)
            for name in {*settings, *inside}]
    return sorted(rows, key=lambda row: (not row["working"], row["owner"]["slug"], row["user"]))


def _user(server: ServerConfig, name: str, setting: dict | None, there: dict | None, *,
          working: bool) -> dict:
    user = User.named(name)
    setting = setting or {"has_screen": False, "isolation": "", "run": ""}
    there = there or {}
    screen = there.get("screen")
    token = str(screen.get("token") or "") if isinstance(screen, dict) else ""
    return {"user": name, "owner": owner_of(server, user.home, user.slug), **setting,
            "working": working or bool(setting["run"]),
            "uid": there.get("uid"), "logged_in": bool(there.get("logged_in")),
            "folders": _dicts(there.get("folders")),
            # a token of another shape could never open the screen: the relay refuses it
            "screen": {"token": token, "since": screen.get("since"),
                       "in_use": bool(screen.get("in_use"))}
            if isinstance(screen, dict) and SCREEN_TOKEN.fullmatch(token) else None}
