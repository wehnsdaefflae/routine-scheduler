"""Observations of the kinds that run a command: `util`, `script`, `shell`.

A run that is told only an exit code retries unchanged, so the wording carries what the code
hides: who killed the command, which secrets it ran without, and where the rest of its output is.
"""

from __future__ import annotations

import json

from . import exit_attribution, outputs
from .asks import dialog_reply


def shell(obs: dict) -> str:
    """The command's exit and output. No advice on a non-zero exit: here that is usually the
    answer, not a mistake.
    """
    if refused := obs.get("jail_refused"):
        return f"OBSERVATION (shell NOT run — the jail refused it): {refused}"
    where = f", in {obs['cwd']}" if obs.get("cwd") else ""
    return (f"OBSERVATION (shell, exit {obs['exit']}{where}{exit_attribution.note(obs)}):\n"
            + _output(obs) + _jail_note(obs) + _killed_note(obs))


def util(obs: dict) -> str:
    """A library util's run — or its discovery verbs (`search`, `list`, `show`)."""
    if obs.get("name") == "search":
        return (f"OBSERVATION (util search {obs.get('query')!r} — closest utils "
                "by keyword; the full catalog is always in CAPABILITIES):\n"
                + obs["listing"])
    if obs.get("listing") is not None:
        return "OBSERVATION (util list — available global utils):\n" + obs["listing"]
    if obs.get("source") is not None:
        out = (f"OBSERVATION (util show — source of {obs['target']!r}; revise it with "
               "write_util: 'content' for a full rewrite, or 'anchor'/'replacement' "
               "to patch it in place):\n" + obs["source"])
        if obs.get("hint"):
            out += "\n\n[hint] " + obs["hint"]
        return out
    if obs.get("missing"):
        return _missing_util(obs)
    return _call(obs, "util")


def script(obs: dict) -> str:
    """A run of one of the routine's own scripts."""
    if obs.get("missing"):
        return (f"OBSERVATION (script {obs['name']!r} does not exist). Available: "
                f"{_available(obs)}. Author it first — write_file scripts/{obs['name']}.py, "
                "a PEP 723 script whose docstring header carries "
                "'<name> — <summary>', 'net:', 'secrets:' — then call it again. "
                "Script names are lowercase letters/digits with '-' or '_'.")
    return _call(obs, "script")


def _available(obs: dict) -> str:
    return ", ".join(obs.get("available") or []) or "(none yet)"


def _missing_util(obs: dict) -> str:
    """No such util: the exact `script` call when the name is a routine-local script, otherwise
    the names to pick from.
    """
    if obs.get("script_match"):
        call = json.dumps({"kind": "script", "name": obs["name"],
                           "args": obs.get("args") or []}, ensure_ascii=False)
        return (f"OBSERVATION (util {obs['name']!r} does not exist — it is a ROUTINE-"
                f"LOCAL script, scripts/{obs['name']}.py). Nothing ran. Call it as: "
                f"{call}. If \"script\" is not among your action kinds, this recipe's "
                "tools: list leaves it out — file a report naming the script.")
    return (f"OBSERVATION (util {(obs.get('target') or obs['name'])!r} does not exist). "
            f"Available: {_available(obs)}. Pick one of those (run `util name=list` for their "
            "usage), or write it with write_util, then call it.")


def _call(obs: dict, kind: str) -> str:
    """A util or script call: stopped at the secret gate, refused before it ran, or its result."""
    if obs.get("declined_secrets") or obs.get("pending_secrets"):
        return _secret_gate(obs, kind)
    if err := obs.get("error"):
        return f"OBSERVATION ({kind} {obs.get('name')} NOT run): {err}"
    if refused := obs.get("jail_refused"):
        return f"OBSERVATION ({kind} {obs['name']} NOT run — the jail refused it): {refused}"
    body = _output(obs)
    if obs.get("usage"):
        body += f"\n[usage] {obs['usage']}"
        if obs.get("retry_free"):
            # said out loud: an uncharged turn the run does not know about buys nothing
            body += ("\n[free retry] This was the tool's own USAGE REFUSAL, so it cost this "
                     "run NO TURN: your next action lands on the same turn index. Correct "
                     "the call from the usage above and emit it now.")
    body += _withheld_secrets(obs) + _jail_note(obs)
    if obs.get("hint"):
        body += f"\n[hint] {obs['hint']}"
    return f"OBSERVATION ({kind} {obs['name']}, exit {obs['exit']}):\n{body}{_killed_note(obs)}"


def _output(obs: dict) -> str:
    """What the command printed, plus the pointer to what the observation could not carry."""
    body = obs.get("stdout") or "(no stdout)"
    if obs.get("stderr"):
        body += f"\n[stderr]\n{obs['stderr']}"
    return body + outputs.pointer_note(obs)


def _jail_note(obs: dict) -> str:
    """Why a command was refused inside a write root its run holds, or found no login where it ran
    (`sandbox/jailnotes.py`).
    """
    said = ""
    if carved := obs.get("carved_roots"):
        said += f"\n[note] {', '.join(carved['paths'])}: {carved['note']}"
    if missed := obs.get("machine_logins"):
        said += f"\n[note] {missed['note']}"
    if unknown := obs.get("machine_effects_unknown"):
        said += f"\n[note] {unknown['note']}"
    return said


def _killed_note(obs: dict) -> str:
    """Which SIGNAL a negative exit stands for and whether memory was the cause, with the next
    move; "" for an ordinary exit.
    """
    if not obs.get("killed_by"):
        return ""
    if obs.get("kill_cause") == "oom_kill":
        peak = obs.get("children_vm_hwm_kb")
        gb = f"{peak / 1024 / 1024:.1f} GB" if peak else "unknown"
        return ("\n[killed] the child was stopped by "
                f"{obs['killed_by']} and the peak memory across this run's children was "
                f"{gb} — this is the OUT-OF-MEMORY killer, not a fault in the command. "
                "Re-running it unchanged will be killed again: process the work in smaller "
                "chunks, stream instead of loading everything, or raise the memory ceiling.")
    return (f"\n[killed] the child was stopped by {obs['killed_by']} — it did not fail on its "
            "own, something outside it ended it (a supervisor, a deploy, a manual kill). The "
            "command's own correctness is not what this exit code reports.")


def _secret_gate(obs: dict, kind: str) -> str:
    """The secret-exposure gate stopped the call: why, and what to do next.

    A DECLINE is only counted, never naming what the user just protected; a PENDING request
    names them, being the run's own open ask.
    """
    if declined := obs.get("declined_secrets"):
        why = (f"secret exposure declined for {len(declined)} "
               f"secret{'s' if len(declined) != 1 else ''} it declares")
    else:
        why = f"secret exposure pending for {', '.join(obs['pending_secrets'])}"
    head = f"OBSERVATION ({kind} {obs['name']} NOT run — {why}): "
    if obs.get("dialog"):
        return head + dialog_reply(
            obs, "request", f"call {kind} {obs['name']!r} again, your answer in its `say` (the "
            "call re-submits the exposure request)",
            f"The {kind} does not run, and no secret is exposed, until they decide.")
    text = head + str(obs["reason"])
    if obs.get("answer"):
        text += f"\nThe user's verbatim reply: {obs['answer']}"
    return text


def _withheld_secrets(obs: dict) -> str:
    """The notes on a call that RAN without all of its declared secrets, "" when it got them all.

    Said because, from inside the command, a withheld secret looks like one nobody provisioned.
    A denied name is only counted; an undecided one is named, because it can be requested.
    """
    out = ""
    if wo := obs.get("withheld_optional"):
        bits = []
        if wo.get("undecided"):
            bits.append(f"{', '.join(wo['undecided'])} (not yet granted — if this call "
                        "actually needed it, request exposure via ask_user with "
                        f"request 'secret:{wo['undecided'][0]}')")
        if wo.get("denied"):
            bits.append(f"{wo['denied']} declined by the user")
        out += "\n[note] optional secret(s) withheld from this call: " + "; ".join(bits)
    if n := obs.get("withheld_declined"):
        out += (f"\n[note] {n} required secret{'s' if n != 1 else ''} this call declares "
                f"{'were' if n != 1 else 'was'} withheld: you declined exposing "
                f"{'them' if n != 1 else 'it'} to this routine. The call ran WITHOUT "
                f"{'them' if n != 1 else 'it'} — if it failed for want of a credential, that "
                "is why; the mapping is editable on the routine page (secret exposure), or "
                "file a deferred ask_user explaining why this routine needs it.")
    if vs := obs.get("withheld_verb_scoped"):
        ran = f"the verb '{vs['verb']}'" if vs.get("verb") else "no verb (the default path)"
        out += (f"\n[note] verb-scoped secret(s) not injected: {', '.join(vs['secrets'])} — "
                f"this call ran {ran}; the util's `secrets:` line binds them to other verbs")
    return out


#: Action kind -> its renderer.
RENDERERS = {"shell": shell, "util": util, "script": script}
