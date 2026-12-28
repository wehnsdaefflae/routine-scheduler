"""Whether a run can have the isolation its routine asks for — the one answer every door that
starts or resumes a run obeys (`Runner.fire_blocker`, `Runner.resume_blocker`, the engine's own
boot), and the console's test of a run gate.

A routine set to the virtual machine never runs in the Landlock jail instead: the setting is a
security measure, so a run that cannot have it is refused with the reason.
"""

from __future__ import annotations

import os
from pathlib import Path

from rsched.config import RoutineConfig, ServerConfig, load_routine
from rsched.core import memo
from rsched.core.paths import expand, within
from rsched.sandbox.machine import client

#: How long the broker gets to say what state the machine is in: it answers from memory.
_ANSWER_S = 2.0


def refusal(server: ServerConfig, cfg: RoutineConfig) -> str:
    """Why no run of this routine may start now, in the operator's words, or "" when one may."""
    if cfg.isolation == "landlock":
        split = _split_store(server, cfg)
        return f"{cfg.slug} runs in the Landlock jail, and {split}" if split else ""
    asked = f"{cfg.slug} is set to run in the virtual machine (`isolation: vm`)"
    if server.machine_network is None:
        return (f"{asked}, and the machine's network rule (`machine_network` in config.yaml) "
                "cannot be read, so what its commands could reach is unknown — correct the rule")
    if why := _split_store(server, cfg) or _unavailable():
        return (f"{asked}, and {why}. It is not run in the Landlock jail instead; set "
                "`isolation: landlock` to choose the jail")
    return ""


def _unavailable() -> str:
    """Why the machine takes no run now, or "". Asking never starts it: one that is off or
    suspended starts for the run's own lease.
    """
    try:
        state = client.ask(client.control_dir(), "state", timeout=_ANSWER_S)
    except client.MachineError as exc:
        return str(exc)
    if state.get("state") == "failed":
        return ("the machine failed and waits for the operator to power it off: "
                f"{state.get('last_error') or 'its broker gives no reason'}")
    return str(state.get("settings_error") or "")


def _split_store(server: ServerConfig, cfg: RoutineConfig) -> str:
    """Which folder this run and a routine on the other side may both write, or "". File locks are
    not shared between the host and the machine, so a database there would lose what one side wrote.
    Between two routines it is the one in the machine that is refused; a conversation or a
    background task is refused on either side, because no routine's check looks for it.
    """
    if not cfg.fs_write_roots or (cfg.isolation == "landlock"
                                  and _real(cfg.dir.parent) == _real(server.routines_home)):
        return ""
    for mine in cfg.fs_write_roots:
        if across := _across(server, cfg, mine):
            return (f"{mine} is also written by {across[0]}, whose commands run in the "
                    f"{_other_side(cfg)}: {_NO_LOCKS}. Give both the same isolation, or take the "
                    "folder from one")
    return ""


_NO_LOCKS = ("file locks do not reach from one to the other, so what both write there could be "
             "lost")


def _other_side(cfg: RoutineConfig) -> str:
    return "Landlock jail" if cfg.isolation == "vm" else "virtual machine"


def _across(server: ServerConfig, cfg: RoutineConfig, folder: str | Path) -> list[str]:
    """The routines whose commands run on the other side and may write in `folder`."""
    at = _real(folder)
    return [slug for slug, isolation, roots in map(_side, _routines(server.routines_home))
            if isolation not in ("", cfg.isolation) and slug != cfg.dir.name
            and any(within(at, theirs) or within(theirs, at) for theirs in roots)]


def grant_warning(server: ServerConfig, cfg: RoutineConfig, folders: list[str]) -> str:
    """What the person who is asked to let this run write in `folders` should know about the other
    side, or "". Nothing refuses such a grant: the run is under way, and only its next start is
    checked. Another conversation is not looked for.
    """
    named = [f"{folder} is also written by {', '.join(across)}"
             for folder in folders if (across := _across(server, cfg, folder))]
    if not named:
        return ""
    return (f"{'; '.join(named)}, whose commands run in the {_other_side(cfg)}, unlike this one's: "
            f"{_NO_LOCKS}")


def _real(path: str | Path) -> Path:
    """The folder itself: two routines may name one folder by different links."""
    return Path(os.path.realpath(expand(path)))


def _side(routine_dir: Path) -> tuple[str, str, list[Path]]:
    """(directory name, isolation, write roots) of a routine; isolation "" when its file cannot be
    read, and then it does not run on either side.
    """
    def read() -> tuple[str, str, list[Path]]:
        cfg, _ = load_routine(routine_dir)
        return ((routine_dir.name, "", []) if cfg is None else
                (routine_dir.name, cfg.isolation, [_real(r) for r in cfg.fs_write_roots]))

    path = routine_dir / "routine.yaml"
    return memo.memoized(f"isolation-side:{path}", [path], read)


def _routines(home: Path) -> list[Path]:
    if not home.is_dir():
        return []
    return [d for d in sorted(home.iterdir()) if (d / "routine.yaml").is_file()]
