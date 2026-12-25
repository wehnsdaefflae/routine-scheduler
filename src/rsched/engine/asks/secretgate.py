"""The SECRET-EXPOSURE gate: the approval a util or script call needs before it sees a credential.

One question — may THIS call see THESE secrets — answered from the routine's standing
(`exposure.secret_state`) and, when undecided, by asking the user through the ordinary decision
record. Only undecided REQUIRED names ask. An optional or a declined one is withheld and the call
proceeds: a decline protects the credential, and forbidding the util is a `util:` grant's job.
"""

from __future__ import annotations

from rsched.engine.actions.actionschema import PSEUDO_UTILS
from rsched.engine.actions.executor import script_home
from rsched.execution import scripts
from rsched.utils import calltree, library

from .dialog import still_pending
from .exposure import exposable, secret_state
from .protocol import handle_ask


def gate_util_secrets(loop, action: dict, poll_s: float) -> dict | None:
    """None lets the util call proceed; otherwise the pending observation of a call that did NOT
    run. Judged over the util's whole `calls:` tree, at CALL time.
    """
    ctx = loop.ctx
    name = str(action.get("name") or "")
    home = ctx.server.libraries_home
    if name in PSEUDO_UTILS or not library.exists(home, name):
        return None                     # discovery / missing-util paths expose no secrets
    needs = calltree.util_needs(home, name)
    return _gate(loop, kind="util", name=name,
                 undecided=_undecided(ctx, needs.secrets, needs.optional), poll_s=poll_s)


def gate_script_secrets(loop, action: dict, poll_s: float) -> dict | None:
    """The SAME gate for a per-routine script, over its own header AND the `calls:` utils it
    declares: one jail and one env cover the whole call tree.
    """
    ctx = loop.ctx
    name = str(action.get("name") or "")
    if (home := script_home(ctx, name)) is None:
        return None                     # the missing-script path exposes no secrets
    needed, _net, optional = scripts.needs(home, name, ctx.server.libraries_home)
    return _gate(loop, kind="script", name=name, undecided=_undecided(ctx, needed, optional),
                 poll_s=poll_s)


def _undecided(ctx, needed: set[str], optional: set[str]) -> list[str]:
    """The names this call declares that nobody has decided about yet."""
    return [s for s in exposable(ctx, needed, optional) if secret_state(ctx, s) == "undecided"]


def _gate(loop, *, kind: str, name: str, undecided: list[str], poll_s: float) -> dict | None:
    """ONE blocking access request covering every undecided name. `kind` is the action kind the
    observation carries AND the noun its prose uses ("util" / "script").
    """
    if not undecided:
        return None
    ctx = loop.ctx
    if ctx.depth > 0:
        return {"kind": kind, "name": name, "pending_secrets": undecided,
                "reason": "secret exposure to this routine is not yet granted, and a "
                          "sub-workflow cannot ask the user — the TOP-LEVEL run must call "
                          f"{kind} {name!r} once to trigger the approval."}
    ask = handle_ask(loop, {
        "question": f"Expose secret{'s' if len(undecided) > 1 else ''} "
                    f"{', '.join(undecided)} to routine '{ctx.routine.slug}'? Its {kind} "
                    f"call '{name}' declares them.",
        "mode": "blocking",
        "request": [f"secret:{s}" for s in undecided],
        # the prose must match the enforcement: a TIMEOUT refuses the call, a DECLINE only
        # withholds the credentials
        "default": f"the {kind} is NOT run and the secrets stay unexposed until decided "
                   f"(declining withholds just these credentials and lets the {kind} run "
                   "without them; it does not disable it)"},
        poll_s)
    if ask.get("dialog"):
        # calling it again re-submits, and so replaces, the request: its subject is its ids
        return {"kind": kind, "name": name, "pending_secrets": undecided, **still_pending(ask)}
    if not ask.get("answered"):
        return {"kind": kind, "name": name, "pending_secrets": undecided, **still_pending(ask),
                "reason": "the secret-exposure request is still open — do other work and "
                          f"retry the {kind} once it is settled."}
    # a decline given AT THE ASK is in the overlay by now, so the executor withholds it exactly
    # like a `grants:` false row and the call proceeds
    return None
