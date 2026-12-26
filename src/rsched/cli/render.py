"""A live run's transcript events as terminal lines — the `run-once` stream.

It stays in step with `runs.transcript.EVENT_TYPES`: every type has a renderer in `_EVENTS`, and
one it does not know is shown as its bare name, never dropped.
"""

from __future__ import annotations

from collections.abc import Callable

from rsched.core.actionkinds import BRIEF_FIELD
from rsched.engine.children import child
from rsched.engine.finish import recipeproposal
from rsched.runs.transcript import PERFORMED, is_performed


def render_event(event: dict) -> str:
    """One transcript event as the text a person reads at a prompt."""
    kind = event.get("type")
    payload = event.get("payload", {})
    if kind == "header":
        who = event.get("orchestrator", {})
        return f"── run {event.get('run_id')} · {who.get('endpoint')}:{who.get('model')} ──"
    if kind == "assistant_action":
        return (f"[{event.get('turn')}] {payload.get('say', '')}\n"
                f"    → {payload.get('kind')}: {_action_brief(payload)}")
    if renderer := _EVENTS.get(str(kind)):
        return renderer(payload)
    return f"    · {kind}"


# ── actions ────────────────────────────────────────────────────────────────────────────────

def _child_brief(p: dict) -> str:
    return (f"{p.get('label') or ''} [{p.get('workflow') or 'general-task'}]"
            f"{' seq' if p.get('mode') == 'sequential' else ''}")


def _kill_brief(p: dict) -> str:
    """A background call is addressed by its string handle, a child run by its number."""
    return f"handle={p['handle']}" if p.get("handle") else f"#{p.get('n')}"


def _wait_brief(p: dict) -> str:
    if p.get("all"):
        return "all"
    return f"#{p.get('n')}" if p.get("n") else "any"


_ACTION_BRIEFS: dict[str, Callable[[dict], str]] = {
    "util": lambda p: f"{p.get('name')} {' '.join(p.get('args') or [])}".strip(),
    "shell": lambda p: (p.get("command") or "")[:80],
    "read_file": lambda p: p.get("path") or ", ".join(p.get("paths") or []),
    "memory_read": lambda p: p.get("name") or " ".join(p.get("args") or []),
    "memory_write": lambda p: f"{p.get('name')}{' (delete)' if p.get('delete') else ''}",
    "child": _child_brief,
    "kill": _kill_brief,
    "wait": _wait_brief,
    "ask_user": lambda p: (p.get("question") or "")[:60],
}


def _action_brief(p: dict) -> str:
    """What the action addresses: its own renderer's words, else its identifying field — so a
    new kind never renders blank.
    """
    kind = str(p.get("kind"))
    if brief := _ACTION_BRIEFS.get(kind):
        return brief(p)
    return str(p.get(BRIEF_FIELD.get(kind, ""), "") or "")


# ── observations ───────────────────────────────────────────────────────────────────────────

def _util_result(p: dict) -> str:
    return f"util {p.get('name')}: " + ("missing" if p.get("missing") else f"exit {p.get('exit')}")


def _write_util_result(p: dict) -> str:
    state = ("pending approval" if p.get("pending_approval") else
             "declined" if p.get("declined") else
             "selftest ok" if p.get("selftest_ok") else "selftest failed")
    return f"write_util {p.get('name')}: {state}"


def _child_result(p: dict) -> str:
    if p.get("rejected"):
        return f"child REJECTED: {p.get('reason')}"
    return (f"child run #{p.get('n')} started"
            + (" (sequential, background)" if p.get("mode") == "sequential" else ""))


def _wait_result(p: dict) -> str:
    done = ", ".join(f"#{f['n']}:{f['status']}" for f in p.get("finished", []))
    return f"wait → {done or ('timeout' if p.get('timed_out') else 'nothing new')}"


_OBSERVATIONS: dict[str, Callable[[dict], str]] = {
    "util": _util_result,
    "shell": lambda p: f"shell: exit {p.get('exit')}",
    "write_util": _write_util_result,
    "child": _child_result,
    "wait": _wait_result,
}


def _observation(p: dict) -> str:
    kind = p.get("kind")
    if is_performed(p):     # it answers no action above it, so the line names its own
        ended = (f"not performed: {p.get('error')}" if kind == PERFORMED
                 else f"exit {p['exit']}" if "exit" in p else "error" if p.get("error") else "ok")
        return f"    ⦿ for rule {p[PERFORMED]['by']}, {p[PERFORMED]['action']} → {ended}"
    if renderer := _OBSERVATIONS.get(str(kind)):
        return f"    ← {renderer(p)}"
    if isinstance(rode := p.get("then_script"), dict):
        return f"    ← {kind} → then_script {rode.get('name')}: exit {rode.get('exit')}"
    if p.get("then_script_skipped"):
        return f"    ← {kind} failed — then_script not run"
    return f"    ← {kind}"


# ── everything else ────────────────────────────────────────────────────────────────────────

def _injection(p: dict) -> str:
    """The channel, not just the text: an oversight rung injects too, and it is not the person."""
    who = f" ↑ {p.get('source') or 'a rung above'}" if p.get("via") == "oversight" else ""
    return f"    + injected{who}: {p.get('text', '')[:80]}"


def _oversight_dispatch(p: dict) -> str:
    return (f"    ↑ rung {p.get('rung')} fired at turn {p.get('turn')} "
            f"({p.get('reason') or 'interval'}), judging turns {p.get('since_turn')}–"
            f"{p.get('turn')} on {p.get('oversight_turns')} turns of its own")


def _oversight_directive(p: dict) -> str:
    return (f"    ↑ rung {p.get('rung')}: {p.get('verdict')} · {p.get('disposition')} · "
            f"next rung in {p.get('next_rung_in')} turns")


def _oversight_skipped(p: dict) -> str:
    rung = f" rung {p['rung']}" if p.get("rung") else ""
    return f"    ↑ oversight{rung} skipped: {p.get('reason') or 'no reason recorded'}"


def _cancelled(p: dict) -> str:
    brief = f" · {p['brief']}" if p.get("brief") else ""
    return f"    ✕ cancelled by the user: {p.get('kind')}{brief}"


def _compaction(p: dict) -> str:
    if p.get("before_estimated_tokens") is not None:
        return (f"    ⇣ compacted context ({p['before_estimated_tokens']} → "
                f"{p['after_estimated_tokens']} estimated tokens)")
    return f"    ⇣ compacted context ({p.get('before_chars')} → {p.get('after_chars')} chars)"


def _child_start(p: dict) -> str:
    label = child.mode_short(str(p.get("mode") or ""))
    return f'    ↳ {label} #{p.get('n')} "{p.get('label')}" started ({p.get('workflow')})'


def _child_end(p: dict) -> str:
    label = child.mode_short(str(p.get("mode") or ""))
    return f"    ↰ {label} #{p.get('n')} {p.get('status')} — {p.get('turns')} turns"


def _refusal(p: dict) -> str:
    model = f" · {p['model']}" if p.get("model") else ""
    takeover = f" → {p['takeover_model']} takes over" if p.get("takeover_model") else ""
    return (f"    ⊘ refusal flagged ({p.get('where')}{model}): "
            f"{p.get('message', '')[:120]}{takeover}")


def accounting_line(p: dict) -> str:
    """A `stopping_update` in the words the console's transcript uses for it
    (`static/components/transcript/obs-accounting.js`).
    """
    if p.get("goal_reached"):
        return ("the finish line is reached: scheduling stops; a Decisions card asks to "
                "confirm retiring the routine")
    if p.get("revisions") == recipeproposal.NONE:
        # the run answered the recipe ask and named no revision: an answer, not an accounting
        return "the run found its own recipe sound — no revision proposed"
    judged = " · ".join(f"{i} {v}" for i, v in (p.get("judged") or {}).items())
    met = f" · proved {', '.join(p['met'])}" if p.get("met") else ""
    disputed = (f" · a check of the transcript disputed {', '.join(p['disputed'])}"
                if p.get("disputed") else "")
    return f"accounting: {judged or 'nothing owed'}{met}{disputed}"


def _stages_skipped(p: dict) -> str:
    entered = ", ".join(p.get("entered") or []) or "none"
    return f"    ↷ stages skipped: {', '.join(p.get('skipped') or [])} (entered: {entered})"


#: Every event type whose line needs only its payload; `render_event` words the other two.
_EVENTS: dict[str, Callable[[dict], str]] = {
    "observation": _observation,
    "question": lambda p: f"    ? [{p.get('mode')}] {p.get('question')}",
    "answer": lambda p: f"    ! answered: {p.get('text', '')[:80]}",
    "user_injection": _injection,
    "oversight_dispatch": _oversight_dispatch,
    "oversight_directive": _oversight_directive,
    "oversight_skipped": _oversight_skipped,
    "oversight_no_directive":
        lambda p: f"    ↑ rung {p.get('rung')} handed back no directive ({p.get('status')})",
    "oversight_failed": lambda p: f"    ✗ oversight failed: {p.get('error', '')[:120]}",
    "action_cancelled": _cancelled,
    "error": lambda p: f"    ✗ error ({p.get('where')}): {p.get('message', '')[:120]}",
    "compaction": _compaction,
    "child_start": _child_start,
    "child_end": _child_end,
    "refusal": _refusal,
    "stopping_update": lambda p: f"    — {accounting_line(p)} —",
    "stages_skipped": _stages_skipped,
    "finish": lambda p: f"── finish: {p.get('status')} ──\n{p.get('summary', '')}",
}
