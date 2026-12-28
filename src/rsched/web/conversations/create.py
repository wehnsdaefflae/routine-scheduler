"""Creating a conversation: the composer's form, the POST that turns it into config and fires the
first reply, and the defaults the composer shows.

Every field is a PRE-START choice. Reply #1 boots with what `routine.yaml` holds when it starts,
so rules, folders, models and permissions are all parsed and validated here, before the
conversation exists — a field misread is a reply that ran with the wrong access.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Annotated, cast, get_args

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict

from rsched.config import (
    DEFAULT_DELIBERATION,
    DELIBERATION_LEVELS,
    RoutineConfig,
    ServerConfig,
    load_routine,
)
from rsched.config.base import DEFAULT_ISOLATION, Isolation
from rsched.connections import store as oauth_store
from rsched.connections.providers import PROVIDERS
from rsched.core.paths import atomic_write_json
from rsched.endpoints.window import model_window_problem
from rsched.library import reads, workflows
from rsched.library import rules as rules_mod
from rsched.permissions.declarations import library_requires
from rsched.runs import conversations as conv_mod
from rsched.runs import isolation as isolation_mod
from rsched.settings.config_fields import validate_efforts, validate_models, validate_roots
from rsched.web.files.attachments import save_attachments
from rsched.web.routines.authority import (
    PermissionsBody,
    permission_layers_detail,
    resolve_permission_layers,
)
from rsched.web.runs.draining import refuse_while_draining

from .common import fire_first_reply

router = APIRouter(tags=["conversations"])

#: The budgets the composer offers, each a whole number (-1 = unlimited where it applies).
BUDGET_FIELDS = ("max_turns", "max_total_turns", "max_wall_clock_min", "max_total_tokens",
                 "max_cost", "ask_timeout_min")
_RESTARTING = ("the server is restarting — the conversation was NOT created. Start it again "
               "in a moment, once the server is back.")
#: Strong references, so a running autolabel task is not garbage-collected.
_autolabel_tasks: set[asyncio.Task] = set()


class ComposerForm(BaseModel):
    """What the new-conversation composer sends, as multipart form fields. A blank field keeps
    the conversation default; the structured ones arrive as JSON strings.

    Unknown fields are FORBIDDEN: a composer newer than this process would otherwise have its
    new fields dropped in silence, and a 422 names them instead.
    """

    model_config = ConfigDict(extra="forbid")

    text: str = ""              # the first message — blank only when a playbook seeds it
    playbook: str = ""          # a library playbook that seeds instruction.md
    workdir: str = ""           # the project directory: write root #1
    model: str = ""             # shorthand: one catalog model for main + tool_call
    models: str = ""            # JSON {role: catalog model}, wins over `model`
    efforts: str = ""           # JSON {role: low|…|max} — each role's reasoning effort
    max_turns: str = ""         # per REPLY …
    max_total_turns: str = ""   # … except this one: cumulative over the conversation
    max_wall_clock_min: str = ""
    max_total_tokens: str = ""
    max_cost: str = ""          # whole-$ cap on NOTIONAL spend
    ask_timeout_min: str = ""   # minutes a BLOCKING question waits before its stated default
    deliberation: str = ""      # one of DELIBERATION_LEVELS
    permissions: str = ""       # JSON — the capabilities panel's {active, capabilities}
    fs_read_roots: str = ""     # JSON array of absolute (or ~/) paths
    fs_write_roots: str = ""
    rules: str = ""             # JSON array of library rule slugs
    connections: str = ""       # JSON {provider: connected account}
    isolation: str = ""         # where its commands run: landlock | vm
    files: list[UploadFile] = []   # the first message's attachments


# ---- one form field each, into config or the 400 that names it ------------------------------


def _strings(raw: str, field: str, of: str) -> list[str]:
    """A JSON array of strings; blank reads as empty."""
    if not raw.strip():
        return []
    try:
        values = json.loads(raw)
    except ValueError:
        values = None
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise HTTPException(400, f"{field}: expected a JSON array of {of}")
    return values


def _role_map(raw: str, field: str, value: str) -> dict:
    """A JSON `{role: …}` object; blank reads as empty."""
    if not raw.strip():
        return {}
    try:
        roles = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(400, f"{field}: invalid JSON ({exc})") from None
    if not isinstance(roles, dict):
        raise HTTPException(400, f"{field}: must be a {{role: {value}}} object")
    return roles


def _roots(raw: str, field: str) -> list[str]:
    """Folder access, through the one grant check. A folder need not exist yet."""
    return validate_roots(field, _strings(raw, field, "paths"))


def _rules(server: ServerConfig, raw: str) -> list[str] | None:
    """The picked rule slugs, or None for the conversation default. A slug the library does not
    have is refused: the conversation would hold a rule nobody wrote.
    """
    if not raw.strip():
        return None
    picked = [s for v in _strings(raw, "rules", "rule slugs") if (s := v.strip())]
    known = set(reads.doc_slugs(server.rules_home))
    if unknown := [s for s in picked if s not in known]:
        raise HTTPException(400, f"rules: no such rule in the library: {', '.join(unknown)}")
    return picked


def _connections(raw: str) -> dict[str, str] | None:
    """`{provider: account}`, each account connected NOW. Stricter than the later PATCH, which
    lets a binding precede its connection: here the first reply fires at once.
    """
    if not raw.strip():
        return None
    try:
        wanted = json.loads(raw)
    except ValueError:
        wanted = None
    if not isinstance(wanted, dict):
        raise HTTPException(400, "connections: expected a JSON object")
    connected = {(c.get("provider"), str(c.get("account"))) for c in oauth_store.list_connections()}
    out: dict[str, str] = {}
    for provider, account in wanted.items():
        if provider not in PROVIDERS:
            raise HTTPException(400, f"connections.{provider}: unknown provider "
                                     f"(known: {', '.join(sorted(PROVIDERS))})")
        if not isinstance(account, str) or not account.strip():
            raise HTTPException(400, f"connections.{provider}: must be an account label")
        if (provider, account.strip()) not in connected:
            raise HTTPException(400, f"connections.{provider}: no connected account "
                                     f"{account.strip()!r} — connect it in Settings first")
        out[provider] = account.strip()
    return out or None


def _models(server: ServerConfig, form: ComposerForm) -> dict[str, str] | None:
    """The model roles, or None for the instance default: `model` seeds main and tool_call, and
    `models` wins over it role by role. Every name is in the catalog with a window that can run
    a turn.
    """
    roles: dict[str, str] = {}
    if name := form.model.strip():
        if name not in server.models:
            raise HTTPException(400, f"unknown model {name!r} — add it to the catalog first")
        if problem := model_window_problem(server, name):
            raise HTTPException(400, problem)
        roles = {"main": name, "tool_call": name}
    if form.models.strip():
        roles |= validate_models(server, _role_map(form.models, "models", "model-name"))
    return roles or None


def _efforts(raw: str) -> dict[str, str] | None:
    return validate_efforts(_role_map(raw, "efforts", "level")) or None


def _isolation(server: ServerConfig, raw: str, slug: str) -> Isolation:
    """Where the conversation's commands run; refused while no run could have it, because the
    first reply fires at once.
    """
    chosen = raw.strip() or DEFAULT_ISOLATION
    if chosen not in get_args(Isolation):
        raise HTTPException(400, f"isolation: {chosen!r} is not one of "
                                 f"{', '.join(get_args(Isolation))}")
    mode = cast("Isolation", chosen)
    probe = RoutineConfig(slug=slug, dir=server.conversations_home / slug, isolation=mode)
    if why := isolation_mod.refusal(server, probe):
        raise HTTPException(409, f"the conversation was NOT created — {why}")
    return mode


def _budgets(form: ComposerForm) -> dict[str, int] | None:
    budgets: dict[str, int] = {}
    for key in BUDGET_FIELDS:
        if value := getattr(form, key).strip():
            try:
                budgets[key] = int(value)
            except ValueError:
                raise HTTPException(
                    400, f"{key} must be a whole number (-1 = unlimited)") from None
    return budgets or None


def _permission_layers(server: ServerConfig, raw: str) -> tuple[list[str] | None, dict | None]:
    """The held permission docs and their capabilities, resolved exactly as a later save of the
    same panel; (None, None) for the conversation defaults.
    """
    if not raw.strip():
        return None, None
    try:
        body = PermissionsBody.model_validate_json(raw)
    except ValueError as exc:
        raise HTTPException(400, f"invalid permissions payload: {exc}") from None
    return resolve_permission_layers(server, body, {})


# ---- creating one ---------------------------------------------------------------------------


@router.post("/conversations")
async def create_conversation(request: Request,
                              form: Annotated[ComposerForm, Form()]) -> dict:
    """Create a conversation and fire its first reply. A refusal at any step leaves nothing
    behind, so a retry never makes a second one.
    """
    server = request.app.state.server
    text = form.text.replace("\r\n", "\n")   # multipart encodes newlines CRLF; \n is canonical
    playbook, workdir, deliberation = (form.playbook.strip(), form.workdir.strip(),
                                       form.deliberation.strip())
    if not text.strip() and not playbook:
        raise HTTPException(400, "empty message — write the first message or pick a playbook")
    budgets = _budgets(form)
    if deliberation and deliberation not in DELIBERATION_LEVELS:
        raise HTTPException(400, f"unknown deliberation level {deliberation!r} "
                                 f"(expected one of {DELIBERATION_LEVELS})")
    permissions, capabilities = _permission_layers(server, form.permissions)
    if workdir:
        validate_roots("workdir", [workdir])
    read_roots = _roots(form.fs_read_roots, "fs_read_roots")
    write_roots = _roots(form.fs_write_roots, "fs_write_roots")
    rules = _rules(server, form.rules)
    connections = _connections(form.connections)
    models = _models(server, form)
    efforts = _efforts(form.efforts)
    refuse_while_draining(request, _RESTARTING)
    server.conversations_home.mkdir(parents=True, exist_ok=True)
    slug = conv_mod.new_slug(server.conversations_home)
    isolation = _isolation(server, form.isolation, slug)
    try:
        conv_dir = conv_mod.create_conversation(
            server, slug=slug, first_message=text, workdir=workdir, models=models,
            efforts=efforts, permissions=permissions, capabilities=capabilities,
            deliberation=deliberation, playbook_slug=playbook, budgets=budgets,
            fs_read_roots=read_roots, fs_write_roots=write_roots, rules=rules,
            connections=connections, isolation=isolation)
    except (FileNotFoundError, SyntaxError, ValueError) as exc:
        raise HTTPException(
            500, workflows.unusable_reason(conv_mod.CONVERSE_WORKFLOW, exc)) from exc
    try:
        _attach(conv_dir, await save_attachments(conv_dir, form.files))
        rid = await _fire(request, conv_dir)
    except HTTPException:
        shutil.rmtree(conv_dir, ignore_errors=True)
        raise
    # title and tags, off the reply path
    task = asyncio.create_task(asyncio.to_thread(conv_mod.autolabel, server, conv_dir, text))
    _autolabel_tasks.add(task)
    task.add_done_callback(_autolabel_tasks.discard)
    return {"slug": slug, "run_id": rid}


def _attach(conv_dir: Path, rels: list[str]) -> None:
    """Name the first message's attachments in `instruction.md`, and leave them for the engine,
    which shows the images and PDFs among them at boot.
    """
    if not rels:
        return
    instruction = conv_dir / "instruction.md"
    text = instruction.read_text(encoding="utf-8").rstrip()
    instruction.write_text(text + conv_mod.attachment_note(rels) + "\n", encoding="utf-8")
    atomic_write_json(conv_dir / "state" / "pending-media.json", {"attachments": rels})


async def _fire(request: Request, conv_dir: Path) -> str:
    """Start reply #1 and return its run id; 503 when the runner began draining meanwhile."""
    cfg, _ = load_routine(conv_dir)
    rid = await fire_first_reply(request, cfg) if cfg else None
    if rid is None:   # a brand-new slug is never already active
        raise HTTPException(503, _RESTARTING)
    return rid


@router.get("/conversations/defaults")
def conversation_defaults(request: Request) -> dict:
    """What a new conversation starts with — permission layers, budgets, deliberation, rules —
    and the library's rules to pick from. The composer renders its panels from this, because the
    first reply fires on create and a later toggle would miss it.
    """
    server = request.app.state.server
    available = set(reads.doc_slugs(server.permissions_home))
    active = [p for p in conv_mod.CONVERSATION_PERMISSIONS if p in available]
    capabilities = conv_mod.starting_capabilities(
        active, library_requires(server.permissions_home))
    permissions, capabilities = permission_layers_detail(
        server, active, capabilities, routine_only=conv_mod.ROUTINE_ONLY_PERMISSIONS)
    rule_slugs = reads.doc_slugs(server.rules_home)
    summaries = rules_mod.summaries(server.rules_home, rule_slugs)
    return {"permissions": permissions, "capabilities": capabilities,
            "budgets": dict(conv_mod.CONVERSATION_BUDGETS),
            "deliberation": DEFAULT_DELIBERATION,
            "library_rules": [{"slug": s, "summary": summaries.get(s, "")} for s in rule_slugs],
            "rules": [r for r in conv_mod.CONVERSATION_RULES if r in rule_slugs]}
