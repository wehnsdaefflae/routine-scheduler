"""Observations of the kinds that change the instance's routines and lanes: `schedule_run`,
`create_routine`, `manage_lane`.

The wording is honest about what did NOT happen yet: a draft is not a routine and a queued
proposal is not a change, so `queued` is asked before any success wording reads a payload that is
not there.
"""

from __future__ import annotations

#: The kinds that can come back QUEUED — filed as a proposal for the Decisions page because the
#: run has no user. That is also why every top-level run is granted them (`construct`).
QUEUEABLE_KINDS = ("create_routine", "manage_lane")


def _queued(obs: dict, kind: str) -> str:
    """The one wording for a proposal that was filed instead of applied. It must name what was
    proposed: a run that cannot tell WHICH change is waiting cannot say so in its summary;
    an ack that names nothing reads as a change that lost its payload.
    """
    return (f"OBSERVATION ({kind} QUEUED as proposal {obs.get('id')} — NOTHING CHANGED): "
            f"{obs.get('proposal') or 'the change you asked for'}. {obs.get('next', '')}").strip()


def schedule_run(obs: dict) -> str:
    """A one-shot armed or cancelled, or the reason neither happened."""
    target = obs.get("target")
    if obs.get("unknown_target"):
        sugg = obs.get("suggestions") or []
        valid = obs.get("valid_targets") or []
        hint = f" Did you mean: {', '.join(sugg)}?" if sugg else ""
        listing = f" Valid target slugs: {', '.join(valid)}." if valid else ""
        return (f"OBSERVATION (schedule_run: no routine {target!r} — nothing armed."
                f"{hint}{listing})")
    if obs.get("bad_fire_at"):
        return f"OBSERVATION (schedule_run {target!r} REJECTED): {obs['bad_fire_at']}"
    if "cancelled" in obs:
        which = f"id {obs['id']}" if obs.get("id") else "all armed one-shots"
        return (f"OBSERVATION (schedule_run {target!r}: cancelled {obs['cancelled']} "
                f"one-shot(s) — {which}).")
    return (f"OBSERVATION (schedule_run {target!r}: armed one-shot {obs['armed']} for "
            f"{obs['fire_at']} — the daemon fires it once, then consumes it).")


def create_routine(obs: dict) -> str:
    """A routine created, drafted, proposed or refused."""
    if obs.get("queued"):
        return _queued(obs, "create_routine")
    slug = obs.get("slug")
    if obs.get("rejected"):
        return f"OBSERVATION (create_routine REJECTED): {obs['reason']}{_choice_lists(obs)}"
    if obs.get("already_exists"):
        return (f"OBSERVATION (create_routine: a routine {slug!r} already exists — nothing "
                "created. Pick another slug, or edit the existing routine instead.)")
    if obs.get("error"):
        return (f"OBSERVATION (create_routine {slug!r} FAILED): {obs['error']}. Fix the "
                "slug / workflow / instruction and try again.")
    if obs.get("draft"):
        # a preview must not read as success
        state = "draft UPDATED — confirmation restarted" if obs.get("updated") \
            else "draft stored"
        held = f" HELD: {obs['held']}" if obs.get("held") else ""
        return (f"OBSERVATION (create_routine DRAFT {slug!r} — NOTHING CREATED YET; "
                f"{state}. name {obs.get('name')!r}, workflow {obs.get('workflow')!r}, "
                f"instruction {obs.get('instruction_chars')} chars, beginning: "
                f"{obs.get('instruction_preview', '')[:200]!r}. {obs.get('next')}{held})"
                f"{_choice_lists(obs)}")
    return (f"OBSERVATION (create_routine: created routine {slug!r} from workflow "
            f"{obs.get('workflow')!r}.{_carried(obs)} The daemon's registry rescan (every "
            f"~{obs.get('rescan_s') or 30}s) picks it up and it appears on the dashboard. "
            f"Tell the user it exists, GIVE THEM THE LINK {obs.get('url')} to its page, "
            f"and say what to set next — its schedule and anything its work needs beyond "
            f"the defaults, such as filesystem roots or a bound machine.)")


def _carried(obs: dict) -> str:
    """Which memory notes the new routine was given, and which were asked for and not found —
    said in the text, because a note that did not arrive is exactly what the recipe may be
    asserting is there.
    """
    said = []
    if carried := obs.get("memory_notes_carried"):
        said.append(" Memory notes copied into its notebook: " + ", ".join(carried) + ".")
    if warning := obs.get("memory_notes_warning"):
        said.append(" " + warning)
    return "".join(said)


#: The draft-lint sentences, in the order they are read. Each is a whole sentence already, so
#: the renderer only has to carry it — and it MUST, for the same reason the lists are carried:
#: the model never sees the dict, so a warning that rides only the payload warns nobody.
_LINT_KEYS = ("reserved_warning", "memory_warning", "memory_carry_warning")


def _choice_lists(obs: dict) -> str:
    """The lists a create_routine draft (or a refusal naming an unknown workflow) asks the model
    to put to the user — `workflow_catalog`, `settings_patterns`, `design_checks` — and the
    draft lint's warnings. The handler's `next` points at them, so they must be IN the text —
    the model never sees the dict.
    """
    out = [obs[key] for key in _LINT_KEYS if obs.get(key)]
    if catalog := obs.get("workflow_catalog"):
        out.append("workflow_catalog:")
        out += [f"- {w['slug']}: {w['description']}"
                + (f" — when: {w['when_to_use']}" if w.get("when_to_use") else "")
                for w in catalog]
    if patterns := obs.get("settings_patterns"):
        out.append("settings_patterns:")
        for p in patterns:
            when = f" — when: {p['when']}" if p.get("when") else ""
            out.append(f"- {p['slug']}: {p['summary']}{when}")
            out += [f"    asks: {q}" for q in p.get("asks") or []]
    if checks := obs.get("design_checks"):
        out.append("design_checks:")
        out += [f"- {c}" for c in checks]
    return "\n" + "\n".join(out) if out else ""


def manage_lane(obs: dict) -> str:
    """A lane listed, changed, fired, proposed or refused — with its members in fire order."""
    if obs.get("queued"):
        return _queued(obs, "manage_lane")
    if obs.get("rejected"):
        return f"OBSERVATION (manage_lane REJECTED): {obs['reason']}"
    verb = obs.get("verb")
    if verb == "list":
        names = "; ".join(_lane(lane) for lane in obs.get("lanes") or []) or "none"
        return (f"OBSERVATION (manage_lane list: default_on_failure="
                f"{obs.get('default_on_failure')!r}; lanes — {names}).")
    if verb == "set-default":
        return (f"OBSERVATION (manage_lane: instance default_on_failure set to "
                f"{obs.get('default_on_failure')!r}).")
    if verb == "delete":
        return f"OBSERVATION (manage_lane: deleted lane {obs.get('deleted')!r})."
    if verb == "run":
        return (f"OBSERVATION (manage_lane: armed a sequential fire of lane "
                f"{obs.get('lane_id')!r} ({len(obs.get('members') or [])} member(s)) — "
                "the daemon fires the members in order on its next tick).")
    lane = obs.get("lane") or {}
    sched = (f" and schedule cron={lane['cron']!r} ({lane.get('tz')})" if lane.get("cron")
             else " and no schedule (members fire on their own crons)")
    members = [m["slug"] for m in lane.get("members") or []]
    paused = (" PAUSED (cron gated; an explicit run still works),"
              if lane.get("paused") else "")
    return (f"OBSERVATION (manage_lane {verb}: lane {lane.get('name')!r} ({lane.get('id')}) "
            f"now has members {members},{paused} on_failure={lane.get('on_failure')!r}"
            f"{sched}).")


def _lane(lane: dict) -> str:
    """One listed lane: its members in fire order, which no other action answers."""
    slugs = [str(m.get("slug", "")) for m in (lane.get("members") or [])]
    who = " → ".join(slugs) if slugs else "no members"
    sched = f", cron {lane['cron']!r}" if lane.get("cron") else ""
    paused = ", PAUSED" if lane.get("paused") else ""
    return f"{lane.get('name')!r} ({lane.get('id')}{sched}{paused}): {who}"


#: Action kind -> its renderer.
RENDERERS = {"schedule_run": schedule_run, "create_routine": create_routine,
             "manage_lane": manage_lane}
