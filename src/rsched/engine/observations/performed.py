"""The wording of an action the ENGINE performed for a rule (`engine/actions/perform.py`).

It opens by saying whose action it was, because every other observation answers one of the run's
own. The rule's words and the action are read off the record, so a replay says exactly the same.
"""

from __future__ import annotations

from rsched.runs.transcript import PERFORMED, is_performed


def lead(obs: dict) -> str:
    """What stands before the result of a performed action; "" for every other observation."""
    if not is_performed(obs) or obs.get("kind") == PERFORMED:
        return ""
    mark = obs[PERFORMED]
    return (f"RULE ACTION (performed by the engine for a rule you practise — not your action, no "
            f"turn spent): `{mark['action']}`\n{mark['line']}\n")


def not_performed(obs: dict) -> str:
    """A rule's action the engine did not perform, and why. Nothing is asked of the run."""
    mark = obs[PERFORMED]
    return f"RULE ACTION (NOT performed): `{mark['action']}` — {obs['error']}\n{mark['line']}"
