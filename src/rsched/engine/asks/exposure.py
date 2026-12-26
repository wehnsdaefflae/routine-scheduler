"""Which secrets a call may SEE: the routine's standing on each, and what is withheld from it.

Standing is read from grant ROWS and the run's overlay alone, never inferred from a `util:` grant
whose util declares the name — inferring it would make that grant silently carry credentials. What
a util grant should carry is decided by widening the REQUEST instead (`widen`), in words the
operator reads before the click.

D213, the operator's distinction: the engine refuses for calls IT chose to make (`declined_secrets`,
the `view_image` vision fallback) and withholds for calls the RUN chose (`Withheld`), so a decline
never silently degrades work the run did not ask for. It protects the credential, not the util.
"""

from __future__ import annotations

from typing import NamedTuple

from rsched.execution import childenv
from rsched.permissions.capabilities import split_util_verb
from rsched.secrets import store
from rsched.utils import calltree, library
from rsched.utils.verbs import verb_scope, withheld_for_verb


def secret_state(ctx, secret: str) -> str:
    """One secret's four-state standing for this run: granted | denied | undecided. `grants:`
    rows are the forever states, the run overlay the states for this run.
    """
    eid = f"secret:{secret}"
    row = (ctx.routine.grants or {}).get(eid)
    if eid in ctx.granted_now:
        return "granted"
    if eid in ctx.denied_now or row is False:
        return "denied"
    return "granted" if row is True else "undecided"


def _own_secrets(ctx) -> set[str]:
    """Names in the routine's OWN scoped store: exposed to their owner with no grant and no ask.
    They SHADOW a central value of the same name, so a decision about the central store skips
    them or it asks about a value this run will never be handed.
    """
    try:
        return set(store.load_routine_secrets(ctx.routine.slug))
    except ValueError:
        return set()


def _central(ctx, names: set[str]) -> list[str]:
    """Those of `names` whose value would come from the CENTRAL store."""
    return sorted((names & set(store.load_secrets())) - _own_secrets(ctx)) if names else []


def exposable(ctx, needed: set[str], optional: set[str]) -> list[str]:
    """The names an exposure decision is about: the REQUIRED ones the central store would
    supply. A declared name no store holds needs no decision — the call fails visibly inside.
    """
    return _central(ctx, needed - optional)


def _declined(ctx, names: set[str]) -> list[str]:
    """Those of `names` the user DECLINED, whichever store has the value: the central one, or the
    daemon's own environment, about which nobody is asked but a decline on record still stands.
    """
    supplied = {*_central(ctx, names), *(childenv.daemon_only(names).keys() - _own_secrets(ctx))}
    return sorted(s for s in supplied if secret_state(ctx, s) == "denied")


def declined_secrets(ctx, name: str) -> list[str]:
    """The required secrets util `name` declares that the user DECLINED — for a call the ENGINE
    makes on the run's behalf, which asks nothing but honours a decline already given.
    """
    needs = calltree.util_needs(ctx.server.libraries_home, name)
    return _declined(ctx, needs.secrets - needs.optional)


class Withheld(NamedTuple):
    """What a call that RUNS does not get of the secrets it declares.

    * `optional` — a `?`-declared name the routine may not see. Never blocks and never asks;
      an undecided one is requestable, so it may be named.
    * `declined` — a REQUIRED name the user DECLINED. Only a count reaches the model: a denial
      enumerates nothing.
    """

    optional: tuple[str, ...] = ()
    declined: tuple[str, ...] = ()

    @property
    def names(self) -> set[str]:
        """Every name to scrub from the child env — `childenv.scoped_env`'s `withhold`."""
        return {*self.optional, *self.declined}

    def note(self, ctx) -> dict:
        """The observation fields for both reasons; empty when the call got everything."""
        out: dict = {}
        if self.optional:
            undecided = [s for s in self.optional if secret_state(ctx, s) == "undecided"]
            out["withheld_optional"] = {"undecided": undecided,
                                        "denied": len(self.optional) - len(undecided)}
        if self.declined:
            out["withheld_declined"] = len(self.declined)
        return out


def withheld_for_call(ctx, needed: set[str], optional: set[str]) -> Withheld:
    """Both withholdings for one call's transitive declarations."""
    unseen = {s for s in _central(ctx, optional) if secret_state(ctx, s) != "granted"}
    return Withheld(tuple(sorted(unseen | set(_declined(ctx, optional)))),
                    tuple(_declined(ctx, needed - optional)))


def withheld_for_util(ctx, name: str) -> Withheld:
    """`withheld_for_call` over a UTIL's transitive declarations."""
    home = ctx.server.libraries_home
    if not library.exists(home, name):
        return Withheld()
    needs = calltree.util_needs(home, name)
    return withheld_for_call(ctx, needs.secrets, needs.optional)


def withheld_verb_scoped(ctx, name: str, args: list) -> dict:
    """What a VERB-SCOPED declaration withheld from THIS call, as the observation field —
    `{"verb": <the verb that ran, or None>, "secrets": [names]}`, empty when the call tree binds
    no secret to a verb. Reported because, inside the util, a withheld secret looks exactly like
    an unprovisioned one. A call naming NO verb withholds every bound name.
    """
    home = ctx.server.libraries_home
    if not library.exists(home, name):
        return {}
    withheld, verb = withheld_for_verb(home, name, [str(a) for a in (args or [])])
    return {"withheld_verb_scoped": {"verb": verb, "secrets": withheld}} if withheld else {}


# -- what a UTIL GRANT carries --------------------------------------------------------------


def carried(ctx, entry: str) -> list[str]:
    """The secrets a grant of the util entity `<name>[:<verb>]` should carry: exposable, still
    UNDECIDED (an allow on a util never re-opens a declined secret), and reachable by the
    granted verb — a `NAME@verb` secret bound to another verb never rides.
    """
    home = ctx.server.libraries_home
    bare, verb = split_util_verb(entry)
    if not library.exists(home, bare):
        return []
    needs = calltree.util_needs(home, bare)
    scope = verb_scope(home, bare)
    return [name for name in exposable(ctx, needs.secrets, needs.optional)
            if (not verb or not scope.get(name) or verb in scope[name])
            and secret_state(ctx, name) == "undecided"]


def widen(ctx, ids: list[str], question: str) -> tuple[list[str], str]:
    """`(the entity ids this access request should really carry, the question that says so)`.

    Every `util:` id adds the secrets that util declares, so one decision makes the granted
    util usable. A request carrying nothing new is returned exactly as it came.
    """
    extra: list[str] = []
    for rid in ids:
        if rid.startswith("util:"):
            extra += [n for n in carried(ctx, rid.partition(":")[2])
                      if f"secret:{n}" not in ids and n not in extra]
    if not extra:
        return ids, question
    return [*ids, *(f"secret:{n}" for n in extra)], _named_in(question, extra)


def _named_in(question: str, names: list[str]) -> str:
    """The question, saying which credentials the click also exposes. Appended to the run's own
    prose: the card renders the prose, not the entity ids.
    """
    plural = len(names) > 1
    return (f"{question.rstrip()}\n\n[This grant also exposes the util's own declared "
            f"secret{'s' if plural else ''} to this routine: {', '.join(names)} — allowing "
            f"the util allows {'them' if plural else 'it'}.]")
