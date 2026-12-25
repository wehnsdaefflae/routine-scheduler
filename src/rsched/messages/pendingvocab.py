"""A queued proposal's VOCABULARY, judged before it is written (`pending.queue`).

A proposal whose values the operator's accept would refuse must never become a card: the
refusal belongs on the turn the run filed, where it can still be corrected. Each value is
judged against the LIVE vocabulary — the library on disk, the registry, the lane store's own
tuples — never a copy of one. Only a value the accept would refuse is refused here, with one
deliberate exception: a member NEW to its lane that names no routine, as on every lane path.
A kind with no fixed vocabulary answers "".
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.core.ids import is_slug
from rsched.fleet import lanes
from rsched.library import patterns, workflows

if TYPE_CHECKING:
    from rsched.config import ServerConfig

#: The lane verbs the Decisions page can materialize. `run` never reaches a queue (a fire is
#: ephemeral), and anything else would be a card whose accept answers "not a creation".
LANE_QUEUE_VERBS = ("create", "update", "delete", "set-default")


def problem(server: ServerConfig, kind: str, fields: dict) -> str:
    """"" when the accept would take this proposal's field values, else the sentence the filing
    is refused with — the offending field first, then the vocabulary that was allowed instead.
    """
    if kind == "create_routine":
        return _routine_problem(server, fields)
    if kind == "manage_lane":
        return _lane_problem(server, fields)
    return ""


def _routine_problem(server: ServerConfig, fields: dict) -> str:
    """The three fields of a queued creation drawn from a fixed vocabulary: the slug's SHAPE,
    the workflow pattern and the settings pattern. The rest is free text.
    """
    slug = str(fields.get("slug") or "").strip()
    if not is_slug(slug):
        return (f"slug: {slug!r} is not kebab-case. `authoring.scaffold` refuses it on the "
                "operator's accept click, so the proposal could never be built — a slug is "
                "lowercase letters, digits and hyphens, starting with a letter or a digit.")
    workflow = str(fields.get("workflow") or "").strip()
    known = sorted(w["slug"] for w in workflows.list_workflows(server.libraries_home))
    if workflow not in known:
        why = (" `generate` is the conversation flow's own choice — it DRAFTS a new pattern "
               "while a user watches, and the Decisions page has no way to draft one, so it is "
               "never a queued proposal's workflow."
               if workflow == "generate" else "")
        return (f"workflow: {workflow!r} is not a pattern the library holds.{why} Pick one the "
                f"library has: {', '.join(known)}.")
    # Refused on exactly the condition the scaffold raises on: a NAMED pattern the store does
    # not hold. An omitted one is sound — the accept lets the recommender choose.
    pattern = str(fields.get("pattern") or "").strip()
    if pattern and patterns.document(server.libraries_home, pattern) is None:
        held = ", ".join(patterns.documents(server.libraries_home))
        return (f"pattern: {pattern!r} is not a settings pattern this library holds, so "
                f"`authoring.scaffold` refuses it on the accept click. It holds: "
                f"{held or '(none)'}. Omit it to let the recommender choose.")
    return ""


def _lane_problem(server: ServerConfig, fields: dict) -> str:
    """Every lane field drawn from a fixed vocabulary, in the order the accept would hit them:
    the verb, the lane id or name that verb needs, the failure policy, the cron, the members.
    """
    # deferred: the registry is the layer above — the one place that knows which routines exist
    from rsched.runs import registry

    verb = str(fields.get("verb") or "").strip()
    if verb not in LANE_QUEUE_VERBS:
        return (f"verb: {verb!r} is not a lane change this queue can materialize. Proposable: "
                f"{', '.join(LANE_QUEUE_VERBS)}.")
    # `set-default` REQUIRES the policy (it is the whole change); create/update take it as an
    # optional override, where absent means "inherit the instance default".
    policy = str(fields.get("on_failure") or "").strip()
    if verb == "set-default":
        if policy not in lanes.ON_FAILURE:
            return (f"on_failure: {policy!r} is not a mid-chain-failure policy — "
                    f"{' or '.join(lanes.ON_FAILURE)}. A lane set-default is that value.")
    elif policy and policy not in lanes.ON_FAILURE:
        return (f"on_failure: {policy!r} is not a mid-chain-failure policy — "
                f"{' or '.join(lanes.ON_FAILURE)}, or omit it to inherit the instance default.")
    if verb in ("update", "delete") and not str(fields.get("target") or "").strip():
        return (f"target: a lane {verb} needs the lane id, which `verb=list` returns (an opaque "
                "handle; do not construct one). Without it the accept answers 404.")
    if verb == "create" and not str(fields.get("name") or "").strip():
        return ("name: a lane needs a display name — `lanes.create` refuses one without it on "
                "the accept click.")
    if "cron" in fields:
        try:
            lanes.check_cron(str(fields.get("cron") or ""))
        except ValueError as exc:
            return (f"cron: {exc}. A lane schedule is a five-field cron expression in the "
                    "server's zone, e.g. '0 10 * * *'; '' clears one.")
    members = fields.get("members")
    if isinstance(members, list):
        lane = lanes.get(server.routines_home, str(fields.get("target") or "").strip())
        if unknown := lanes.unknown_members(map(str, members), registry.scan(server), lane):
            return (f"members: {', '.join(repr(m) for m in unknown)} "
                    f"{'is' if len(unknown) == 1 else 'are'} not a routine this instance has. A "
                    "lane may only name routines that exist in the registry; `verb=list` and "
                    "the Routines page name them.")
    return ""
