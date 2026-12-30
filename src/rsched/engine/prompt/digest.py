"""The STATE DIGEST — what earlier runs left this one, composed once at boot.

Cross-run continuity as an ordered list of blocks: where the routine stands (phase, working plan,
goals and finish line), what is in its workspace, what it noted and remembers, how its last run
ended, and what the user has asked or answered since. Every growing block is CAPPED and names
where the rest is, since the digest is re-read on every turn; a block with nothing to say is
absent. Composing it reads the disk and writes nothing, so boot drains before it calls.
"""

from __future__ import annotations

import json
from pathlib import Path

from rsched.core.paths import read_json
from rsched.engine.memory import index as memory_index
from rsched.engine.memory import notes
from rsched.engine.observations import outputs
from rsched.fleet import sharedstores
from rsched.messages import channels, inbox, patchreceipt, questions

from . import digesttail, finish_digest

#: The working plan is a skeleton, not a document: a longer one belongs in `stages/<name>.md`.
PLAN_MAX_LINES = 60

#: How many files a directory listing may name: enough to orient, and a run that needs the rest
#: lists the directory itself.
DIR_LIST_MAX = 40


def dir_listing(directory: Path) -> str:
    """`name (123B)` for the files in `directory`, MOST RECENTLY WRITTEN FIRST and capped.

    Recency is the useful axis for a run reading its own workspace, and the one that survives
    truncation. Empty string when the directory holds no files.
    """
    files = [p for p in directory.iterdir() if p.is_file()]
    try:
        files.sort(key=lambda p: (-p.stat().st_mtime, p.name))
    except OSError:                      # a file vanishing mid-scan is not worth a failure
        files.sort(key=lambda p: p.name)
    shown = [f"{p.name} ({p.stat().st_size}B)" for p in files[:DIR_LIST_MAX]
             if p.exists()]
    if not shown:
        return ""
    more = len(files) - len(shown)
    return ", ".join(shown) + (f" … and {more} more file(s) not listed" if more > 0 else "")


def plan_text(routine_dir: Path) -> str:
    """`state/plan.md` trimmed to `PLAN_MAX_LINES`, "" when there is none."""
    plan = routine_dir / "state" / "plan.md"
    if not plan.is_file():
        return ""
    lines = plan.read_text(encoding="utf-8").strip().splitlines()
    if len(lines) <= PLAN_MAX_LINES:
        return "\n".join(lines)
    return "\n".join(lines[:PLAN_MAX_LINES]) + (
        f"\n[... {len(lines) - PLAN_MAX_LINES} more lines — read_file state/plan.md for the "
        "rest, and TRIM it: a plan this long belongs in stages/<name>.md]")


def _phase(routine_dir: Path) -> str:
    phase = read_json(routine_dir / "state" / "phase.json")
    return (f"Current phase: {json.dumps(phase, ensure_ascii=False)}" if phase
            else "Current phase: (none recorded — likely the first run)")


def _working_plan(routine_dir: Path) -> str:
    """The run's own living decomposition — a conversation's spine, since it has no compiled
    recipe. The run writes it; the engine only carries it forward.
    """
    plan = plan_text(routine_dir)
    if not plan:
        return ""
    return ("WORKING PLAN (state/plan.md — YOUR living decomposition of this job; the "
            "step marked in progress is where you are. Revise it as the work teaches "
            "you: tick off what is done, re-order, add what you discovered, drop what "
            "turned out unnecessary. Delete the file once the job is finished):\n" + plan)


def _state_files(routine_dir: Path) -> str:
    state_dir = routine_dir / "state"
    if not state_dir.is_dir():
        return ""
    return "state/ (newest first): " + (dir_listing(state_dir) or "(empty)")


def _recent_notes(routine_dir: Path) -> str:
    """Captured notes reach the next run without a read; the full file stays on demand."""
    noted = notes.tail(routine_dir)
    if not noted:
        return ""
    return ("Recent notes (state/notes.md tail — findings captured via the note "
            "field; read_file the full file for older ones):\n" + noted)


def _background_tasks(routine_dir: Path) -> str:
    tasks = read_json(routine_dir / "state" / "background.json")
    if not isinstance(tasks, list) or not tasks:
        return ""
    lines = "\n".join(
        f"- [{t.get('state', '?')}] {t.get('label', '?')} (id {t.get('taskid', '?')})"
        + (" — result already delivered" if t.get("delivered") else " — still running")
        for t in tasks)
    return ("Background tasks you launched (detached; each reports its result back HERE "
            "as a message when it finishes — relay any newly-finished result to the user, "
            "and answer 'how's it going?' from this list):\n" + lines)


def _stage_modules(routine_dir: Path) -> str:
    stages_dir = routine_dir / "stages"
    if not stages_dir.is_dir():
        return ""
    names = [p.name for p in sorted(stages_dir.iterdir()) if p.is_file() and p.suffix == ".md"]
    if not names:
        return ""
    return ("stages/ stage modules (read the relevant one on demand with read_file): "
            + ", ".join(names))


def _artifacts(routine_dir: Path) -> str:
    """Deliverables so far, so a reply extends what it already made instead of rebuilding it.

    The line is UNCONDITIONAL: a run that has never written a file is exactly the one that
    does not know the surface exists, so an empty or absent directory still names it (D351).
    """
    art_dir = routine_dir / "artifacts"
    arts = dir_listing(art_dir) if art_dir.is_dir() else ""
    if not arts:
        # `dir_listing` lists FILES, and only the top level — so a store whose deliverables all
        # sit in subdirectories lists as nothing. Say what the listing knows, never that the
        # surface is empty: three live routines hold everything one level down.
        deeper = sum(1 for p in art_dir.rglob("*") if p.is_file()) if art_dir.is_dir() else 0
        held = (f"holds no file directly, though {deeper} are in subdirectories of it"
                if deeper else "is empty")
        return (f"artifacts/ {held} — it is the primary surface for deliverable files "
                "(the user sees them rendered in the side panel): write a deliverable to "
                "artifacts/<name>, never hand over a bare path elsewhere.")
    return ("artifacts/ delivered so far, newest first (the user sees these rendered in "
            "the side panel; re-writing a filename UPDATES that artifact in place — "
            "extend what is there instead of making report-2.md): " + arts)


def _held_rules(held_rules: list[str] | None) -> str:
    if not held_rules:
        return ""
    return ("GENERAL RULES you practise — read one with read_rule when its moment "
            "comes and apply the principle to your own case:\n"
            + "\n".join(f"- {line}" for line in held_rules))


def _last_result(routine_dir: Path) -> tuple[str, str]:
    """The previous run's result block, and that run's name ("" when there was none).

    The writer chooses a summary's length, so it is bounded in characters: the head is kept and
    the marker names the file for the rest.
    """
    runs_dir = routine_dir / "runs"
    results = sorted(runs_dir.glob("*/result.md")) if runs_dir.is_dir() else []
    if not results:
        return "Last run result: (no previous runs)", ""
    last = results[-1]
    name = last.parent.name
    return (f"Last run result ({name}):\n"
            + digesttail.clip(last.read_text(encoding="utf-8").strip(),
                              read_with=f"runs/{name}/result.md")), name


def _memory(routine_dir: Path) -> list[str]:
    """The `.memory/` index — a note past its `stale_after` under its OWN heading, not among the
    notes to consult — or the bare note names when the index is missing.
    """
    mem_dir = routine_dir / ".memory"
    index = mem_dir / "INDEX.md"
    if index.exists():
        return memory_index.digest_blocks(index.read_text(encoding="utf-8"))
    names = [p.name for p in sorted(mem_dir.glob("*.md"))] if mem_dir.is_dir() else []
    if not names:
        return []
    return [".memory/ notes (INDEX.md is MISSING — re-save each with "
            "memory_write to rebuild it): " + ", ".join(names)]


def _queued_freight(routine_dir: Path) -> str:
    """Inbox freight THIS leg may not consume (a resumed leg drains only the live vias) — named,
    never delivered, so the run does not misread it as absent.
    """
    freight = inbox.queued_freight(routine_dir, exclude_vias=channels.LIVE_MESSAGE_VIAS)
    if not freight:
        return ""
    lines = "\n".join(
        f"- [report {f['report']} from {f['from'] or 'a sibling routine'}] {f['text']}"
        if f.get("report") else
        f"- [{f['via'] or 'queued'} · {f['ts'][:16]}] {f['text']}"
        for f in freight)
    return ("QUEUED FOR THIS ROUTINE'S NEXT FRESH RUN (not delivered to this leg; "
            "read the file in inbox/ before describing any of it as open):\n" + lines)


def _open_questions(open_qs: list[dict]) -> str:
    """A question carrying a `config_patch` names the control that would apply it — a prose
    answer never does.
    """
    if not open_qs:
        return ""
    lines = "\n".join(f"- [{q['qid']}] {q['question']} (asked {q.get('asked', '?')})"
                      + patchreceipt.pending_suffix(q) for q in open_qs)
    return f"Open deferred questions (still unanswered):\n{lines}"


def _answer_files(pair: dict) -> str:
    """The files an answer came with, as continuation lines under it, or "". The PATHS are what a
    run acts on — `read_file` and `view_image` resolve them — and the engine hands an image of
    them to the model besides (`engine/loop/boot.attach_answer_media`).
    """
    rels = [str(r) for r in pair.get("attachments") or []]
    return "".join(f"\n  attached: {rel}" for rel in rels)


def _answers(deferred_qa: list[dict]) -> str:
    """Each answer carries its verdicts — patch applied or not, a decline, a proof — in the one
    order it shares with the mid-run door (`messages/questions.py`).
    """
    if not deferred_qa:
        return ""
    lines = "\n".join(f"- Q: {p['question']}\n  A: {p['answer']}"
                      + questions.verdict_lines(p) + _answer_files(p) for p in deferred_qa)
    return f"ANSWERS received to earlier questions (consume now):\n{lines}"


def state_digest(routine_dir: Path, deferred_qa: list[dict], open_qs: list[dict], *,
                 held_rules: list[str] | None = None,
                 store_notes: list[dict] | None = None, goals: list[dict] | None = None,
                 conversation: bool = False, jobs_section: str = "",
                 recipe_unlocked: bool = False, recipe_ask: bool = True) -> str:
    """The digest's blocks in prompt order, joined; the absent ones leave no gap.

    `store_notes`, `deferred_qa` and `jobs_section` are what boot drained and composed
    beforehand, which keeps this pure and delivers each exactly once.
    """
    last_result, last_run = _last_result(routine_dir)
    blocks = [
        sharedstores.digest_section(store_notes or []),
        jobs_section,
        _phase(routine_dir),
        _working_plan(routine_dir),
        # Said once, here: the finish line, the goals, what a finish owes and what the last run
        # left unmet.
        finish_digest.digest_section(routine_dir, goals=goals or [], conversation=conversation,
                                     recipe_unlocked=recipe_unlocked, recipe_ask=recipe_ask),
        _state_files(routine_dir),
        _recent_notes(routine_dir),
        _background_tasks(routine_dir),
        _stage_modules(routine_dir),
        _artifacts(routine_dir),
        _held_rules(held_rules),
        last_result,
        # The engine's process record, less the last run's own entry: its summary is the result
        # printed just above.
        digesttail.ledger_tail(routine_dir, skip_run=last_run),
        *_memory(routine_dir),
        # Spilled output an EARLIER run paid for has no other route into the prompt.
        outputs.digest(routine_dir),
        _queued_freight(routine_dir),
        _open_questions(open_qs),
        _answers(deferred_qa),
    ]
    return "\n\n".join(block for block in blocks if block)
