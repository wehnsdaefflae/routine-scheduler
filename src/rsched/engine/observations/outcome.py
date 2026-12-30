"""Whether an observation is a FAILURE, and how that failure counts.

A non-zero exit is a callable's failure signal, but some tools document a code as an ANSWER
("poll in progress"), and tallying those as repeat failures would teach runs to dismiss the
warning. So a tool DECLARES them on its docstring header — `informational-exits: 2` — and the
engine never infers them: identical exits on identical polls are also what a broken call looks
like. A declaration excuses only the exit code, never another failure beside it.
"""

from __future__ import annotations

import re

from rsched.engine.actions import thenscript
from rsched.engine.actions.canon import brief_value
from rsched.execution import scripts
from rsched.runs import transcript
from rsched.utils import library
from rsched.utils.header import USAGE_ERROR_EXIT, parse_header

#: Keys whose mere PRESENCE means the action did not do what it was asked (failure is spelled
#: differently per kind).
_FAILURE_KEYS = ("error", "missing", "rejected", "declined", "declined_secrets",
                 "pending_secrets", "edit_failed", "callers")

#: The gates that refuse before the work starts, `False` when they did. A new `*_ok` flag joins
#: them, or its refusal reads as success.
_GATE_FLAGS = ("lint_ok", "selftest_ok", "header_ok")

#: The header key — deliberately not `exits:`, which tools use for human-readable prose.
INFO_EXITS_KEY = "informational-exits:"

#: One entry: a small exit code, optionally glossed (`2 (a poll in progress)`). Anything else
#: declares nothing, so the exit keeps counting — the safe direction for a typo.
_ENTRY_RE = re.compile(r"^(\d{1,3})\s*(?:[(\[\-—:].*)?$", re.DOTALL)


def is_failure(obs: dict) -> bool:
    """Did this observation report a failure? The one classifier every consumer asks.

    A non-zero `exit` counts for every kind, `shell` included (whose non-zero exit is often
    the answer), because "did that fail" wants the reader's answer. A present-but-empty
    `problems` list is a pass.
    """
    if int(obs.get("exit") or 0) != 0:
        return True
    if any(obs.get(k) is False for k in _GATE_FLAGS):
        return True
    if any(obs.get(k) for k in _FAILURE_KEYS):
        return True
    # a failed script riding a write fails the action, as the two would have apart
    if isinstance(rode := obs.get(thenscript.FIELD), dict) and is_failure(rode):
        return True
    # a `paths` batch fails per file, and one bad file in eight is still a failure to report
    return any(isinstance(f, dict) and f.get("error") for f in obs.get("files") or [])


def declared_informational(src: str) -> frozenset[int]:
    """The exit codes a util's or script's docstring header declares as informational — read
    off the DOCSTRING, never by executing anything.
    """
    try:
        doc = str(parse_header(src).get("doc") or "")
    except (ValueError, TypeError):
        return frozenset()
    out: set[int] = set()
    for line in doc.splitlines():
        stripped = line.strip()
        if not stripped.lower().startswith(INFO_EXITS_KEY):
            continue
        for raw in stripped[len(INFO_EXITS_KEY):].split(","):
            m = _ENTRY_RE.match(raw.strip())
            if m and int(m.group(1)):        # 0 is not a failure to begin with
                out.add(int(m.group(1)))
    return frozenset(out)


def is_usage_refusal(ctx, obs: dict) -> bool:
    """Is this observation a util's or script's own USAGE refusal — the call the tool rejected
    while teaching the correct one?

    It exits `USAGE_ERROR_EXIT`, the observation CARRIES the usage block (without it the refusal
    teaches nothing, and re-emitting would be a guess), and the tool does not declare that code
    informational. Never a judgement about whether the call was reasonable.
    """
    if str(obs.get("kind") or "") not in ("util", "script"):
        return False
    if int(obs.get("exit") or 0) != USAGE_ERROR_EXIT or not str(obs.get("usage") or ""):
        return False
    action = {"kind": obs.get("kind"), "name": obs.get("name")}
    return USAGE_ERROR_EXIT not in declared_informational(_callee_source(ctx, action))


def informational_only(ctx, action: dict, obs: dict) -> bool:
    """Was this observation's non-zero exit DECLARED informational, and the only thing wrong
    with it? The same question `failure_tally_key` asks, answerable on its own because two
    readers of a kept transcript need the answer after the run.
    """
    code = int(obs.get("exit") or 0)
    if not code or not is_failure(obs):
        return False
    return (code in declared_informational(_callee_source(ctx, action))
            and not is_failure({**obs, "exit": 0}))


def stamp_informational(ctx, action: dict, obs: dict) -> dict:
    """`{INFORMATIONAL_FIELD: True}` for an observation whose only fault was a declared code —
    the fields `loop._observe` folds onto the observation it is about to record. Empty for
    everything else, so no ordinary observation grows a key.
    """
    return {transcript.INFORMATIONAL: True} if informational_only(ctx, action, obs) else {}


def failure_tally_key(ctx, action: dict, obs: dict) -> str:
    """The key this observation's failure is tallied under, or "" when it is not a failure to
    count. The tally (`loop._observe`) and its reader (`predicates.repeated_failure`)
    both ask here, so they cannot disagree.
    """
    if not is_failure(obs):
        return ""
    if informational_only(ctx, action, obs):
        return ""       # the declared code was the ONLY thing wrong with this observation
    return _failure_key(action)


def _failure_key(action: dict) -> str:
    """What makes two failures "the same call": the kind and the thing it acted on. A util or
    script is identified by its name alone — a second attempt with different flags at the util
    that failed is the same call retried.
    """
    kind = str(action.get("kind") or "")
    name = action.get("name") if kind in ("util", "script") else brief_value(action)
    return f"{kind}:{name or ''}"


def _callee_source(ctx, action: dict) -> str:
    """The SOURCE of the util or script this action called — "" when there is none to read
    (a dispatcher verb like `list` included), which declares nothing, so the exit counts.
    """
    # deferred: the executor reaches this module through the loop it dispatches for
    from rsched.engine.actions.scriptcall import script_home

    kind, name = str(action.get("kind") or ""), str(action.get("name") or "")
    if kind not in ("util", "script") or not name:
        return ""
    try:
        if kind == "util":
            return library.read_util(ctx.server.libraries_home, name) or ""
        home = script_home(ctx, name)
        return scripts.script_path(home, name).read_text(encoding="utf-8") if home else ""
    except Exception:       # asked on every observation: the tally yields, never the turn
        return ""
