"""Conversation lifecycle on disk — the Conversations tab's backend core.

A **conversation** is a routine-shaped dir under `conversations_home` (default
`~/conversations/<slug>`): schedule-less, marked `kind: conversation`, and — unlike a
routine — NEVER git-versioned (no `.git`, so the engine's autocommit no-ops; delete means
gone). The user's first message IS instruction.md; every later message resumes the same
run in place (converse semantics), so one conversation = one continuous run with a fresh
budget window per reply. Creation is instant: the `converse` library workflow is
materialized verbatim (no LLM in the path) and the standard rules are bound; a title and
editable tags are generated off-path by `autolabel` via the system model.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from rsched.config import (
    DEFAULT_BUDGETS,
    DEFAULT_CAPABILITIES,
    DEFAULT_DELIBERATION,
    DEFAULT_PERMISSIONS,
    DEFAULT_RULES,
    ServerConfig,
    write_tuning,
)
from rsched.config.schedule import server_tz
from rsched.core.ids import run_ts, tag_list
from rsched.core.paths import atomic_write_yaml, read_yaml

log = logging.getLogger("rsched.runs.conversations")

CONVERSE_WORKFLOW = "converse"
# Stock rule set for a conversation: the routine defaults without decision-record — a
# conversation's spine is its own `state/plan.md` and its reasoning is in the thread — plus
# git-checkpoint (undo points in external project repos the conversation edits; the
# conversation dir itself is unversioned).
CONVERSATION_RULES = [*(r for r in DEFAULT_RULES if r != "decision-record"), "git-checkpoint"]
# Same default permission surface as routines. `detach` (long jobs that outlive a reply) is
# structural for a root conversation, not a permission (engine/loopsetup.build_base_policy).
# Shell stays a one-click opt-in.
CONVERSATION_PERMISSIONS = [*DEFAULT_PERMISSIONS]
# Per-REPLY ceilings (each user message resumes the run with a fresh window — turns, wall
# clock, tokens and subruns all reset) — and by default there are NONE (operator,
# 2026-10-08). A ceiling was always a backstop rather than a pace, and even as a backstop it
# ended replies the work had not finished: the old 10-turn cap was the pace the model planned
# to, and the 40-turn/60-minute one still cut long jobs off mid-step. What bounds a reply is
# what the person asked for — the conversation's GOALS (engine/goals/goals.py): a reply that
# declares itself final must meet every open one, and one that is not final hands back with
# them open. A person can still set any ceiling per conversation; max_child_runs and the subrun
# depth stay structural.
def starting_capabilities(active: list[str], lib: dict[str, dict]) -> dict:
    """A NEW conversation's capabilities: the active docs' raise-then-floor, with the reminder
    layer and run history at the ROUTINE defaults (decided 2026-11-05) — a layer nobody
    switches on never learns anything, and that holds for a conversation too. The create path
    and the composer's preview both read this, so the panel shows what will persist.
    """
    from rsched.permissions.capabilities import capabilities_for, floor_capabilities

    caps = floor_capabilities(active, lib, capabilities_for(active, lib))
    return {**caps, "reminders": DEFAULT_CAPABILITIES["reminders"],
            "runs": DEFAULT_CAPABILITIES["runs"]}


CONVERSATION_BUDGETS = {**DEFAULT_BUDGETS, "max_turns": -1, "max_wall_clock_min": -1,
                        "max_total_tokens": -1, "max_cost": -1,
                        # explicitly, not inherited: a scheduled routine's max_total_turns
                        # DERIVES from max_turns (3x, engine/turnwindow) so an unattended
                        # resume chain is bounded, but "no ceilings by default" is the
                        # operator's decision for a conversation and -1 is how a config says
                        # deliberately unlimited.
                        "max_total_turns": -1}
# Permissions that only make sense for scheduled routines — the UI greys them out.
ROUTINE_ONLY_PERMISSIONS = ["scheduling"]

# The conversation PHASE diagram the Conversations tab shows. A conversation is a LOOP,
# not a one-pass workflow, so its meaningful phase is the live reply cycle — not the single
# converse workflow phase (which is never written to state/phase.json, so the generic
# routine phase graph never lights a node). These two nodes are lit from the live RUN STATE,
# which is a different thing from a phase and keeps its own name (D193).
CONVERSATION_PHASES = [
    {"name": "working", "desc": "the agent is composing a reply"},
    {"name": "waiting for you", "desc": "your turn — send a message to continue"},
]
_WORKING_RUN_STATES = {"queued", "starting", "running"}


def conversation_phase(run_state: str | None) -> str:
    """Map a conversation's live RUN state to its lifecycle phase (the diagram's CURRENT
    node). Anything not actively working — finished, blocked on your answer, brand new — is
    the user's turn.
    """
    return "working" if run_state in _WORKING_RUN_STATES else "waiting for you"

def new_slug(home: Path) -> str:
    """A fresh conversation slug: c-<run_ts>, suffixed on a same-second collision."""
    base = f"c-{run_ts()}"
    slug, n = base, 1
    while (home / slug).exists():
        n += 1
        slug = f"{base}-{n}"
    return slug


def fallback_title(text: str) -> str:
    """No-LLM title: the first non-empty line, tightened."""
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "conversation")
    line = re.sub(r"\s+", " ", line)
    return line[:60] + ("…" if len(line) > 60 else "")


#: How an attachment block opens — written by `attachment_note`, found again by `attachment_rels`.
_ATTACHED = "[attached files "


def attachment_note(paths: list[str]) -> str:
    """The block appended to a message (or instruction.md) that carries file attachments.
    Paths are relative to the conversation dir; the model reads text — and a PDF or an Office
    document, which read_file converts to Markdown (engine/files/docread.py) — with read_file, and
    SEES images and a PDF's pages with the view_image action (shown to it directly when the
    model is multimodal, else described by an image-describing util the engine falls back to).
    Images are auto-shown to a multimodal model already, so view_image is mainly for another
    look.

    This block is prose the model reads, so it names the CAPABILITY, never the util behind it
    — the fallback tool is the engine's choice, not the run's, and naming it here put a util
    name into every conversation that ever carried an attachment.
    """
    if not paths:
        return ""
    lines = "\n".join(f"- {p}" for p in paths)
    return (f"\n\n{_ATTACHED}— read text, PDFs and Office documents (docx/pptx/xlsx, "
            "converted to Markdown) with read_file; SEE images and a PDF's pages with the "
            "view_image action (shown to you directly when this model is multimodal, else "
            "described for you automatically); other binaries via a fitting util]\n"
            f"{lines}")


def attachment_rels(text: str) -> list[str]:
    """The paths the LAST `attachment_note` block in `text` lists — its inverse. A message
    re-sent from the transcript carries its rels on the event; the conversation's FIRST
    message lives in instruction.md, whose rels nothing else records, so the refusal flag
    (web/api_refusal_flag) reads them back from the block itself.
    """
    _, found, block = text.rpartition(_ATTACHED)
    if not found:
        return []
    rels = []
    for line in block.splitlines()[1:]:
        if not line.startswith("- "):
            break
        rels.append(line[2:].strip())
    return rels


def _seed_instruction(pb: dict | None, first_message: str, conv_dir: Path) -> str:
    """instruction.md for a conversation. Without a playbook it IS the first message. With one, the
    playbook's brief (MAIN.md body) leads as the working brief and the first message SPECIALIZES it;
    on-demand detail files are copied into `<conv>/playbook/` so the run can read them with
    read_file (the use-instruction analog: MAIN always loaded, details pulled in on demand).
    """
    if not pb:
        return first_message.rstrip()
    parts = [pb["body"].strip()]
    if pb["details"]:
        (conv_dir / "playbook").mkdir(exist_ok=True)
        for name, body in pb["details"].items():
            (conv_dir / "playbook" / name).write_text(body, encoding="utf-8")
        parts.append("Detail files referenced above live under `playbook/` — read e.g. "
                     f"`playbook/{min(pb['details'])}` with read_file when a step needs it.")
    req = first_message.strip()
    parts.append("---\n## This conversation's specific request\n"
                 + (req or "(none given — follow the playbook above; ask me for any parameters it "
                    "needs before doing work)"))
    return "\n\n".join(parts)


def create_conversation(server: ServerConfig, *, slug: str, first_message: str,  # noqa: PLR0913 — the parameter list IS the composer's config surface (scaffold's twin)
                        workdir: str = "", models: dict[str, str] | None = None,
                        efforts: dict[str, str] | None = None,
                        permissions: list[str] | None = None,
                        capabilities: dict | None = None, deliberation: str = "",
                        playbook_slug: str = "",
                        budgets: dict | None = None,
                        fs_read_roots: list[str] | None = None,
                        fs_write_roots: list[str] | None = None,
                        rules: list[str] | None = None,
                        connections: dict[str, str] | None = None) -> Path:
    """Create <conversations_home>/<slug> ready to run: materialized converse main.md,
    routine.yaml naming the rules it holds, instruction.md = the first message,
    and a schedule-less routine.yaml marked `kind: conversation`. NO git init — a
    conversation is deliberately unversioned (the engine's autocommit no-ops without .git).

    A `playbook_slug` seeds instruction.md from that library playbook's brief (the first message
    specializes it) and records a `playbook: {slug, commit}` binding — the Update-playbook button
    later revises that source playbook from this conversation's deltas.

    `rules` (slugs) and `connections` ({provider: account}) are likewise chosen PRE-START
    (F339): the state digest names each held rule with the moment it applies, read from
    routine.yaml at every boot, so a rule reply #1 needs must be here before it fires.
    `rules=None` keeps the CONVERSATION_RULES default; an explicit list replaces it.

    `fs_read_roots` / `fs_write_roots` are extra folder grants applied at CREATE time (D70):
    they land in routine.yaml's native root lists — the same keys an allow-forever fs grant
    is written to (web.grants_apply) — BEFORE the engine boots, so reply #1 already runs
    with the access (the workdir stays the first root: the project directory).
    """
    from rsched.authoring.adapt import dump_markdown
    from rsched.library import library_docs
    from rsched.library.playbooks import playbooks
    from rsched.library.workflows.library import head_commit, read_workflow
    from rsched.library.workflows.pyworkflow import render_markdown

    conv_dir = server.conversations_home / slug
    if conv_dir.exists():
        raise ValueError(f"conversation dir {conv_dir} already exists")
    meta, raw = read_workflow(server.libraries_home, CONVERSE_WORKFLOW)
    pb = playbooks.read_playbook(server.libraries_home, playbook_slug) if playbook_slug else None
    title = fallback_title(first_message if first_message.strip()
                           else (str(pb["meta"].get("title")) if pb else "conversation"))

    for sub in ("state", "inbox", "attachments", "artifacts"):
        (conv_dir / sub).mkdir(parents=True)
    # the general rules a conversation holds: slugs only — the prose stays in the library.
    # F339: the composer may choose them PRE-START, so the rules reply #1 boots with — named in
    # its digest beside when each applies — are the ones the person picked.
    wanted = CONVERSATION_RULES if rules is None else rules
    available_rules = set(library_docs.slugs(server.rules_home))
    active_rules = [r for r in wanted if r in available_rules]
    commit = head_commit(server.libraries_home)
    main_meta = {"name": title, "slug": slug,
                 "materialized_from": {"slug": CONVERSE_WORKFLOW, "commit": commit,
                                       "version": meta.get("version", 0)},
                 **({"tools": list(meta["tools"])} if meta.get("tools") is not None else {})}
    (conv_dir / "main.md").write_text(dump_markdown(main_meta, render_markdown(raw, meta)),
                                      encoding="utf-8")
    (conv_dir / "instruction.md").write_text(
        _seed_instruction(pb, first_message, conv_dir) + "\n", encoding="utf-8")

    available_perms = set(library_docs.slugs(server.permissions_home))
    active_perms = [p for p in (permissions if permissions is not None
                                else CONVERSATION_PERMISSIONS) if p in available_perms]
    from rsched.permissions.declarations import read_library_requires

    # a caller-resolved mapping (the composer's ⚙ panel, already validated + floored by
    # resolve_permission_layers) wins; otherwise derive it from the active docs — under
    # the SAME raise-then-floor discipline every save applies (decided 2026-07-23: a
    # mapping is floored from BIRTH on every path, so no orphan capability ever persists)
    if capabilities is None:
        capabilities = starting_capabilities(active_perms,
                                             read_library_requires(server.permissions_home))
    cfg = {
        "name": title,
        "slug": slug,
        "kind": "conversation",
        "description": title,
        "enabled": True,
        "schedule": {"cron": "", "tz": server_tz()},
        "workflow": {"library_slug": CONVERSE_WORKFLOW, "library_commit": commit,
                     "version": meta.get("version", 0)},
        **({"playbook": {"slug": playbook_slug, "commit": commit}} if pb else {}),
        **({"models": models} if models else {}),
        **({"efforts": efforts} if efforts else {}),
        "permissions": active_perms,
        "rules": active_rules,
        # D55/F339: OAuth bindings chosen on the composer, so reply #1 already acts as the
        # account instead of failing on an unbound connection and asking mid-run.
        **({"connections": dict(connections)} if connections else {}),
        "capabilities": capabilities,
        "budgets": {**CONVERSATION_BUDGETS,
                    **{k: int(v) for k, v in (budgets or {}).items() if k in DEFAULT_BUDGETS}},
        "retention": {"keep_runs": 1000},   # one continuous run — retention never prunes it
    }
    # workdir first (the project directory — detail/PATCH treat the first write root as it),
    # then the composer's extra folder grants, deduped, in the canonical native-key form.
    # A read+write folder lands in BOTH lists (the workdir convention: the engine's own
    # read_file resolves against fs_read_roots only, so a write-only root would be
    # util-writable yet unreadable to the file actions).
    wd = [workdir.strip()] if workdir.strip() else []
    write_roots = wd + [r for r in (fs_write_roots or []) if r not in wd]
    read_roots = list(write_roots)
    read_roots += [r for r in (fs_read_roots or []) if r not in read_roots]
    if read_roots:
        cfg["fs_read_roots"] = read_roots
    if write_roots:
        cfg["fs_write_roots"] = write_roots
    atomic_write_yaml(conv_dir / "routine.yaml", cfg)
    # tuning.yaml: the standard say contract by default, like a routine (operator,
    # 2026-10-08); the composer and the header panel's slider raise it per conversation, and
    # a pre-start pick governs reply #1 already
    write_tuning(conv_dir, {"deliberation": deliberation or DEFAULT_DELIBERATION})
    return conv_dir


_LABEL_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["title", "tags"],
    "properties": {
        "title": {"type": "string", "description": "3-7 word title for this conversation"},
        "tags": {"type": "array", "items": {"type": "string"},
                 "description": "1-3 short lowercase topic tags (project or domain words)"},
    },
}


def autolabel(server: ServerConfig, conv_dir: Path, text: str) -> None:
    """Best-effort title + tags from the first message via the CONVERSATION'S OWN model —
    the same model its replies use (`for_model("main", …)`, with the system model as the
    fallback when the conversation pins no model), so a conversation set to an uncensored
    model gets its title from that model too, not a default model that might refuse. Runs
    OFF the reply path (the API fires it in a thread). Falls back to the first-line title
    already written at creation; never raises. Only touches name/description/tags — keys the
    engine never writes, so a live run is safe.
    """
    try:
        from rsched.endpoints import EndpointRegistry
        from rsched.endpoints.subcall import subcall

        saved = read_yaml(conv_dir / "routine.yaml", {})
        endpoint, ref = EndpointRegistry(server).for_model(
            "main", saved.get("models") or {}, saved.get("efforts") or {})
        # Silence raises `EmptyReplyError` into the handler below, so the log says the model
        # answered with nothing rather than reporting a JSON parse error on an empty string.
        comp = subcall(
            endpoint, ref,
            [{"role": "user", "content":
              "Title this new conversation with an agent, and tag it. First message:\n---\n"
              + text[:2000] + "\n---\nReturn ONLY the JSON object {title, tags}."}],
            schema=_LABEL_SCHEMA, timeout=60,
            purpose="Conversation title & tags", kind="autolabel")
        import json

        data = comp.parsed if comp.parsed is not None else json.loads(comp.text)
        title = re.sub(r"\s+", " ", str(data.get("title") or "")).strip()[:80]
        # the shared tag rule — a model answering a STRING here would otherwise be read one
        # character per tag (see `ids.tag_list`)
        tags = tag_list(data.get("tags"), limit=3)
        if not title:
            return
        raw = read_yaml(conv_dir / "routine.yaml", {})
        raw["name"] = title
        raw["description"] = title
        if tags:
            raw["tags"] = tags
        # atomic: the daemon scans routine.yaml between replies — never let it read a torn file
        atomic_write_yaml(conv_dir / "routine.yaml", raw)
    except Exception as exc:
        log.info("autolabel skipped for %s: %s", conv_dir.name, exc)
