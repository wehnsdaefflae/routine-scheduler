"""What ONE action must look like, kind by kind: `KIND_FIELDS`, the normalizer that strips a
reply's object down to it, and `validate_action`, the semantic check the flat schema cannot make.

The JSON-Schema layer (`actionschema.py`) stays permissive; required fields and every per-kind
rule are judged here, in code, so the model gets one precise sentence per problem. Each kind's
own rule is one function in `_CHECKS`. Every problem is returned inside the schema-retry cycle:
a refused call is corrected and never becomes a turn.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from rsched.core.actionkinds import (
    ALWAYS_KINDS,
    BACKGROUNDABLE_KINDS,
    KINDS,
    LIST_KINDS,
    PSEUDO_UTILS,
)
from rsched.core.ids import is_slug
from rsched.engine.asks.grammar import ASK_OPTIONS_MAX
from rsched.engine.asks.grammar import field_problems as ask_field_problems
from rsched.engine.goals.goalops import field_problems as goal_field_problems
from rsched.engine.memory import memfields
from rsched.engine.memory.index import is_index_name
from rsched.sandbox.sealtable import MEMORY

from . import childfields, fieldshapes, thenscript
from .finishfields import field_problems as finish_field_problems
from .kindaliases import rewrite as alias_rewrite
from .schema.jobfields import field_problems as job_field_problems
from .schema.reportfields import field_problems as report_field_problems
from .sidefields import SIDE_FIELDS
from .sidefields import problems as side_field_problems

if TYPE_CHECKING:
    from rsched.permissions.grantpolicy import GrantPolicy

# kind → (required fields, allowed extra fields beyond say/kind). `background` is appended below
# for BACKGROUNDABLE_KINDS, never listed here: that tuple is the one statement of which defer.
_OWN_FIELDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "util": (("name",), ("args", "timeout_s")),
    # SPELLINGS of the util call, rewritten into it before any gate (kindaliases.py). `args` is
    # REQUIRED so an alias naming no query is refused without spending a turn.
    "websearch": (("args",), ("timeout_s",)),
    "code_search": (("args",), ("timeout_s",)),
    "script": (("name",), ("args", "timeout_s")),
    "shell": (("command",), ("timeout_s", "path")),
    "write_util": (("name",), ("content", "path", "anchor", "replacement", "all")),
    "remove_util": (("name",), ()),
    "schedule_run": (("target",), ("fire_at", "reason", "cancel", "id")),
    "create_routine": (("target", "name", "prompt"),
                       ("workflow", "pattern", "setup", "done_when", "finish_line", "never",
                        "produces", "carry_notes", "revises", "confirm")),
    "manage_lane": (("verb",), ("target", "name", "members", "on_failure", "cron", "paused")),
    "job": (("verb",), ("id", "title", "brief", "path", "state", "outcome", "summary",
                         "wake", "quiet_days", "accounting")),
    "goal": (("verb",), ("id", "goals", "quote", "evidence")),
    "read_file": ((), ("path", "paths", "start_line", "start_char", "max_lines")),
    "view_image": ((), ("path", "paths", "prompt")),
    "write_file": (("path", "content"), ("append", "then_script")),
    "delete": (("path",), ("recursive",)),
    "move": (("src", "dst"), ()),
    "mkdir": (("path",), ("parents",)),
    "edit_file": (("path", "anchor"), ("replacement", "all", "then_script")),
    "memory_read": ((), ("name", "args", "start_line", "start_char", "max_lines")),
    "memory_write": (("name",), ("content", "about", "delete", "anchor", "replacement", "all",
                                 "stale_after", "verified")),
    "read_rule": (("name",), ()),
    "write_rule": (("name",), ("content", "anchor", "replacement", "all")),
    # ONE kind for a child run, its scheduling in a flat `mode` (childfields.py)
    "child": (("prompt",), ("mode", "workflow", "label", "turns", "model")),
    "detach": (("prompt",), ("workflow", "label")),
    "list_models": ((), ()),
    "children": ((), ()),
    # `n` (a child run) OR `handle` (a background call); `_kill` demands one
    "kill": ((), ("n", "handle")),
    "wait": ((), ("n", "all", "timeout_s")),
    # `question` OR a `questions` batch; the ask grammar demands one
    "ask_user": ((), ("question", "questions", "mode", "options", "default", "config_patch",
                      "request", "blocks_work", "proof", "supersedes")),
    # `options` also files the report as a decision on the operator's Decisions page
    "report": (("title",), ("detail", "target", "answers", "closes", "supersedes", "settles",
                            "options")),
    # no fields of its own — the reasoning IS `say` (`_do_nothing` checks it is not empty)
    "do_nothing": ((), ()),
    "finish": (("status", "summary"), ("accounting", "reply_to", "final", "attention")),
}
#: kind → (required fields, optional fields): what each kind takes beside `say`, `kind` and the
#: side fields. The schema projection and the prompt's field index derive from it.
KIND_FIELDS = {kind: (req, (*opt, "background") if kind in BACKGROUNDABLE_KINDS else opt)
               for kind, (req, opt) in _OWN_FIELDS.items()}

#: The `manage_lane` verbs. The shared `verb` property's enum carries job's and goal's too, so
#: the per-kind check is what holds a lane turn to its own.
LANE_VERBS = ("list", "create", "update", "delete", "set-default", "run")

#: The kinds that address a file by path, which `.memory/` is closed to.
_PATH_KINDS = ("read_file", "view_image", "write_file", "edit_file", "delete", "move", "mkdir")


def normalize_action(obj: dict) -> dict:
    """`obj` with what a decoder or a weak model added around the action removed: an alias
    kind rewritten, a tool-call envelope unwrapped, stray narration folded into `say`, empty
    padding and foreign fields dropped, evidently-intended shapes made canonical.

    Constrained decoders emit OTHER kinds' fields as empty strings/false/null; an empty value
    this kind does not require carries no information, so the validator is shown the model's
    intent rather than the grammar's debris.
    """
    # An alias kind is rewritten FIRST into the util action it spells: its payload often sits
    # in an undeclared field the stripping below would delete.
    if (aliased := alias_rewrite(obj)) is not None:
        obj = aliased
    obj = unwrapped(obj)
    # a stray narration key beside `say` is folded in, never failed on
    for stray in ("thought", "thinking", "reasoning"):
        if stray in obj:
            if not obj.get("say"):
                obj["say"] = obj[stray]
            obj = {k: v for k, v in obj.items() if k != stray}

    kind = obj.get("kind")
    kind_fields = KIND_FIELDS.get(kind) if isinstance(kind, str) else None
    required = set(kind_fields[0]) if kind_fields else set()
    out = {}
    for key, val in obj.items():
        if key in ("say", "kind") or key in required:
            out[key] = val
        elif key == "final" and kind == "finish" and isinstance(val, bool):
            # the one boolean whose `false` is a DECLARATION (not final), never padding
            out[key] = val
        elif val in ("", None, [], {}) or val is False:
            continue
        else:
            out[key] = val
    # A NON-empty foreign field merged into an otherwise-complete action (a stray status:"ok"
    # on a write_file) carries no per-kind meaning and is dropped. While a required field is
    # missing the strays are kept, so the retry error names them.
    if kind_fields is not None:
        req, opt = kind_fields
        complete = all((val := out.get(f)) is not None
                       and not (isinstance(val, str) and not val.strip())
                       for f in req)
        if complete:
            allowed = _allowed_fields(obj, kind, req, opt)
            out = {k: v for k, v in out.items() if k in allowed}
    return fieldshapes.canonical(out)


def unwrapped(obj: dict) -> dict:
    """The action inside a generic tool-call envelope, or `obj` itself when it is not one."""
    if "kind" not in obj and isinstance(obj.get("action"), dict):   # {"action": {...}}
        obj = obj["action"]
    # only an object STILL without a kind is an envelope (else `util name=report` would read
    # as a `report` action)
    if "kind" not in obj:
        inner = (obj.get("parameters") or obj.get("arguments")
                 or obj.get("tool_input") or obj.get("input"))
        tool = obj.get("tool_name") or obj.get("tool") or obj.get("name")
        if isinstance(inner, dict):
            obj = {**inner, **({"kind": tool} if tool and "kind" not in inner else {})}
        elif tool in KINDS:
            obj = {**{k: v for k, v in obj.items() if k not in ("tool_name", "tool", "name")},
                   "kind": tool}
    return obj


def _allowed_fields(obj: dict, kind: object, required: tuple[str, ...],
                    optional: tuple[str, ...]) -> set[str]:
    """Every field `obj` may carry as a `kind` action: its own, `say`/`kind`, the side fields.

    `background` on a kind that may not defer counts as allowed too, so it is neither dropped
    (the action would run synchronously while the model believes it deferred) nor named a
    second time as a stray field: `validate_action` refuses it with the reason.
    """
    allowed = {"say", "kind", *SIDE_FIELDS, *required, *optional}
    if obj.get("background") is not None and kind not in BACKGROUNDABLE_KINDS:
        allowed.add("background")
    return allowed


def validate_action(obj: dict, allowed_kinds: set[str] | None = None,
                    grants: GrantPolicy | None = None) -> list[str]:
    """The problems with an action that already passed the JSON Schema — empty when valid.

    `allowed_kinds` narrows the vocabulary to a workflow's `tools:` allowlist and `grants`
    enforces the routine's CAPABILITIES, so allowed kinds = workflow tools ∩ (base ∪
    capabilities); `ALWAYS_KINDS` pass both, so a run can always end.
    """
    kind = obj.get("kind")
    if not isinstance(kind, str) or kind not in KIND_FIELDS:
        return [f"unknown kind {kind!r}"]
    if allowed_kinds is not None and kind not in ALWAYS_KINDS and kind not in allowed_kinds:
        return [(f"kind={kind} is not available in this workflow — it permits only "
                 f"{sorted(allowed_kinds | set(ALWAYS_KINDS))}; use one of those")]
    if grants is not None and kind not in ALWAYS_KINDS and (denial := grants.deny(obj)):
        return [denial]
    required, optional = KIND_FIELDS[kind]
    problems = [f"kind={kind} requires a non-empty {field!r} field" for field in required
                if (val := obj.get(field)) is None or (isinstance(val, str) and not val.strip())]
    for check in _CHECKS.get(kind, ()):
        problems += check(obj)
    # A script riding a write or edit is validated as the script action it is: the recipe's
    # `tools:` list and the capability layer judge it exactly as they would judge it alone.
    if kind in thenscript.HOSTS:
        problems += thenscript.problems(
            obj, lambda script: validate_action(script, allowed_kinds, grants))
    # The side fields are gated on their own terms (the capability rides the FIELD), so this
    # runs outside the ALWAYS_KINDS exemption above.
    problems += side_field_problems(obj, grants)
    # `background` on a kind that may not defer is refused with the REASON, which the generic
    # stray-field message below would not teach.
    if obj.get("background") is not None and kind not in BACKGROUNDABLE_KINDS:
        problems.append(
            f"kind={kind} cannot run in the background: only a read or a fetch may be deferred "
            f"({', '.join(BACKGROUNDABLE_KINDS)}) — anything else would leave a later action "
            f"reading state it has not changed yet. Drop 'background' and run it synchronously")
    allowed = _allowed_fields(obj, kind, required, optional)
    if stray := [k for k in obj if k not in allowed]:
        problems.append(
            f"fields {stray} do not belong to kind={kind} (allowed: {sorted(allowed)})")
    return problems


def _write_util(obj: dict) -> list[str]:
    problems: list[str] = []
    has_content = obj.get("content") is not None
    has_anchor = obj.get("anchor") is not None
    has_path = bool(obj.get("path"))
    if has_content and not isinstance(obj["content"], str):
        problems.append("kind=write_util requires 'content' to be the script text "
                        "(one string)")
    if not has_content and not has_anchor and not has_path:
        problems.append("kind=write_util needs 'content' (the COMPLETE script), or "
                        "'path' (a readable file the engine installs BYTE-FAITHFULLY "
                        "as the script — for large pre-built utils), or — to patch an "
                        "EXISTING util in place — 'anchor' + 'replacement' "
                        "(edit mode, like edit_file; no full re-emit needed)")
    if has_content and has_anchor:
        problems.append("kind=write_util takes 'content' OR 'anchor'/'replacement', not "
                        "both — a full rewrite and an in-place edit are different intents")
    if has_path and (has_content or has_anchor):
        problems.append("kind=write_util takes 'path' ALONE — it IS the content source "
                        "(the file's exact bytes); drop 'content'/'anchor'")
    # The name becomes a directory under the library: a non-slug (path separators, dots)
    # would write OUTSIDE utils/.
    if not is_slug(str(obj.get("name") or "")):
        problems.append("kind=write_util requires 'name' to be a kebab-case util name")
    elif obj["name"] in PSEUDO_UTILS:
        problems.append(f"kind=write_util: {obj['name']!r} is one of the util action's own "
                        f"catalog verbs ({', '.join(PSEUDO_UTILS)}) — a util by that name "
                        "could never be called; pick another name")
    return problems


def _remove_util(obj: dict) -> list[str]:
    if is_slug(str(obj.get("name") or "")):
        return []
    return ["kind=remove_util requires 'name' to be a kebab-case util name"]


def _schedule_run(obj: dict) -> list[str]:
    problems: list[str] = []
    if not is_slug(str(obj.get("target") or "")):
        problems.append("kind=schedule_run requires 'target' to be a kebab-case routine slug")
    if not obj.get("cancel"):
        if not str(obj.get("fire_at") or "").strip():
            problems.append("kind=schedule_run requires 'fire_at' (an ISO instant or a "
                            "relative offset like '+3d') unless cancel: true")
        if not str(obj.get("reason") or "").strip():
            problems.append("kind=schedule_run requires 'reason' (why the one-shot fires) "
                            "unless cancel: true")
    return problems


def _report_options(obj: dict) -> list[str]:
    # a pick-list the OPERATOR reads stays short
    if len(obj.get("options") or []) <= ASK_OPTIONS_MAX:
        return []
    return [(f"kind=report: at most {ASK_OPTIONS_MAX} 'options' — a longer list "
            "is a question to rephrase, not a menu")]


def _create_routine(obj: dict) -> list[str]:
    if is_slug(str(obj.get("target") or "")):
        return []
    return [("kind=create_routine requires 'target' to be a kebab-case slug for the "
            "new routine")]


def _manage_lane(obj: dict) -> list[str]:
    verb = str(obj.get("verb") or "").strip()
    if verb not in LANE_VERBS:
        return [f"kind=manage_lane requires 'verb' to be one of {list(LANE_VERBS)}"]
    if verb == "create" and not str(obj.get("name") or "").strip():
        return ["kind=manage_lane verb=create requires 'name' (the lane's name)"]
    if verb in ("update", "delete", "run") and not str(obj.get("target") or "").strip():
        return [f"kind=manage_lane verb={verb} requires 'target' (the lane id)"]
    if verb == "set-default" and not str(obj.get("on_failure") or "").strip():
        return [("kind=manage_lane verb=set-default requires 'on_failure' "
                "('stop' or 'continue')")]
    return []


def _do_nothing(obj: dict) -> list[str]:
    # `do_nothing` IS its reasoning, so it is the one kind that checks `say` non-empty.
    if str(obj.get("say") or "").strip():
        return []
    return [("kind=do_nothing requires a non-empty 'say' — it IS the action: what "
            "you checked, and why nothing is due. A do_nothing with no reasoning "
            "records that the run skipped a turn and nothing about why")]


def _kill(obj: dict) -> list[str]:
    # One kill, two namespaces: a child run's NUMBER or a background HANDLE.
    has_n = obj.get("n") is not None
    has_handle = bool(str(obj.get("handle") or "").strip())
    if has_n and has_handle:
        return [("kind=kill addresses ONE thing: 'n' (a child run's number) or "
                "'handle' (a background call's bg1/bg2 …), never both — drop the "
                "one you did not mean")]
    if not has_n and not has_handle:
        return [("kind=kill requires 'n' (the child run's number — `children` "
                "lists them) or 'handle' (a background call's handle, bg1/bg2 …, "
                "from the started observation that named it)")]
    return []


def _one_or_several_paths(obj: dict) -> list[str]:
    """`path` (one file) or `paths` (several): exactly one of them, and no blank entry — the
    schema bounds `paths` but cannot say none of them is blank.
    """
    kind = obj["kind"]
    problems: list[str] = []
    paths = obj.get("paths")
    if paths is not None and not all(p.strip() for p in paths):
        problems.append(f"kind={kind}: 'paths' must be a list of non-empty path strings")
        paths = None
    if not str(obj.get("path") or "").strip() and not paths:
        problems.append(f"kind={kind} requires 'path' (one file) or 'paths' (several)")
    elif str(obj.get("path") or "").strip() and paths:
        problems.append(f"kind={kind} takes 'path' OR 'paths', not both")
    return problems


def _outside_memory(obj: dict) -> list[str]:
    """`.memory/` is reachable ONLY through the memory actions — the engine owns INDEX.md
    there, and generic file access would silently bypass it.
    """
    kind = obj["kind"]
    # only a field the kind HAS is judged: a stray one is named by the stray-field message
    raws = [obj.get("path")]
    if kind in LIST_KINDS:
        raws += obj.get("paths") or []
    if kind == "move":
        raws += [obj.get("src"), obj.get("dst")]
    for raw in raws:
        rel = str(raw or "")
        while rel.startswith("./"):
            rel = rel[2:]
        if rel == MEMORY.name or rel.startswith(f"{MEMORY.name}/"):
            return [MEMORY.worded(kind=kind, lexical=True)]
    return []


def _read_rule(obj: dict) -> list[str]:
    # A rule is read by its catalog SLUG: the name is joined onto the library dir, so a path
    # would read past the run's fs jail.
    name = str(obj.get("name") or "")
    if not name or is_slug(name):
        return []
    return [(f"kind=read_rule: 'name' must be a rule's kebab-case slug as the "
            f'catalog lists it, or "list" for the catalog — got {name!r}')]


def _memory_read(obj: dict) -> list[str]:
    name = str(obj.get("name") or "")
    problems = list(memfields.read_problems(obj, bool(name)))
    # the INDEX is read by the filename the digest points at, the one name that is no slug
    if name and not is_slug(name) and not is_index_name(name):
        problems.append(f"kind=memory_read: 'name' must be a kebab-case topic slug, got {name!r}")
    return problems


def _memory_write(obj: dict) -> list[str]:
    """THREE modes: delete, EDIT MODE (`anchor` + optional `replacement`), and the whole note
    (`content` + `about`). Mixing edit mode with `content` is refused.
    """
    name = str(obj.get("name") or "")
    problems: list[str] = []
    if name and not is_slug(name):
        problems.append(f"kind=memory_write: 'name' must be a kebab-case topic slug, got {name!r}")
    if is_index_name(name):
        problems.append("memory_write: 'index' is reserved — the engine maintains "
                        ".memory/INDEX.md from each note's 'about' line")
    if obj.get("delete"):
        return problems
    if obj.get("anchor") is not None:
        if obj.get("content") is not None:
            problems.append("memory_write: pass EITHER 'content' (the whole note) OR "
                            "'anchor'/'replacement' (an in-place edit), not both")
        if not str(obj.get("anchor") or ""):
            problems.append("memory_write: 'anchor' must be the exact text to replace, "
                            "copied verbatim from memory_read")
    elif obj.get("replacement") is not None or obj.get("all") is not None:
        problems.append("memory_write: 'replacement'/'all' belong to edit mode — pass "
                        "the 'anchor' (the exact text to replace) with them")
    else:
        content = obj.get("content")
        if not isinstance(content, str) or not content.strip():
            problems.append("memory_write requires 'content' (the note's full markdown, "
                            "one string) unless delete: true, or 'anchor' + "
                            "'replacement' to edit the note in place")
        if not str(obj.get("about") or "").strip():
            problems.append("memory_write requires 'about' (the note's one-line INDEX "
                            "entry) unless delete: true")
    return problems


#: kind → its own checks, run in order after the required fields. A kind whose field grammar
#: lives whole in a module of its own names that module's checker. A `model` override is not
#: judged here: only dispatch sees the catalog.
_CHECKS: dict[str, tuple[Callable[[dict], list[str]], ...]] = {
    "ask_user": (ask_field_problems,),
    "report": (report_field_problems, _report_options),
    "job": (job_field_problems,),
    "goal": (goal_field_problems,),
    "finish": (finish_field_problems,),
    "child": (childfields.mode_problems,),
    "write_util": (_write_util,),
    "remove_util": (_remove_util,),
    "schedule_run": (_schedule_run,),
    "create_routine": (_create_routine,),
    "manage_lane": (_manage_lane,),
    "do_nothing": (_do_nothing,),
    "kill": (_kill,),
    "read_rule": (_read_rule,),
    "memory_read": (_memory_read,),
    "memory_write": (_memory_write,),
    **dict.fromkeys(_PATH_KINDS, (_outside_memory,)),
    "read_file": (_one_or_several_paths, _outside_memory),
    "view_image": (_one_or_several_paths, _outside_memory),
}
