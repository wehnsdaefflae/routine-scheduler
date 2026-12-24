"""The append-only record of every change to a routine's `routine.yaml` — WHAT changed and WHO
authorized it (F1020).

`permission_audit` could say a routine's authority had CHANGED and never who changed it: its last
bleed check found five routines whose effective authority had moved, traced three to an
answered card or a capability request in the routine's own run, and could say nothing at all
about `bina`, which had gained `browser-sessions`, `util-authoring` and `write_util`/`revise_util`
with no card and no request anywhere. That was almost certainly a legitimate grant made on the
routine page while bina's run was fixing utils — and it read EXACTLY like drift, because nothing
recorded it. A bleed check that fires on every legitimate grant trains its reader to ignore it,
which is worse than no check.

WHY A LOG AND NOT THE GIT HISTORY. Every write of a routine.yaml is already committed
(`web/routines_common.write_routine_config` → `_git_commit`), so the WHAT has a record. Two
things it cannot answer: a reader inside the sandbox cannot run git over the routines tree (and
`permission_audit` is such a reader), and a commit message names the DOOR
("routine.yaml edit via web (permissions)") rather than the before/after of the keys. This file
is the projection that answers both in one read, in the one place a bleed check already looks.

WHO, derived rather than claimed. Every config-MUTATING route refuses the routine token outright
(`web/app.ROUTINE_TOKEN_DENIED_READS` / `_routine_token_allowed`: "a run that needs a config
change proposes it via ask_user with config_patch"), so a write that reached one of these callers
was authorized by the operator's own primary token. That is what `actor` records — the AUTHORITY
the write ran under, plus the door it came in by. It never claims more: an `apply` the operator
clicked on the Decisions page and a save he made on the routine page are both `operator`, and the
`via` tells them apart.

NEVER A SECOND WRITE PATH. This is a record, not a gate: it is appended AFTER the config write
has landed and it cannot refuse one. A failure to append is logged and swallowed for the same
reason the F337 live-run signal is best-effort — losing the audit line must never cost the
operator the change he asked for. The log is therefore a lower bound on what happened, which is
the honest direction for an audit trail: a line that is there happened.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, read_jsonl

log = logging.getLogger("rsched.config.configlog")

#: One file for the whole instance, beside the other `.control` stores a bleed check reads.
#: Per-routine files would make "what changed across the fleet since the baseline" a directory
#: walk, which is the question `permission_audit` actually asks.
FILE = "config-changes.jsonl"

#: The authority a write ran under. `operator` is the primary token (the only one any
#: config-mutating route accepts); `engine` is a write no request authorized — the scaffolder
#: creating a routine, a branch's copy — which is recorded so the log stays a complete account
#: rather than one that silently omits what it has no actor for.
OPERATOR, ENGINE = "operator", "engine"


def path(routines_home: str | Path) -> Path:
    return Path(routines_home) / ".control" / FILE


def _value(raw: object, key: str) -> Any:
    """One top-level key's value, or None when the mapping does not carry it.

    None and absent are deliberately NOT distinguished: routine.yaml's own loader treats an
    absent key as its default, so a reader of this log would learn nothing from the difference
    and every writer would have to spell a sentinel.
    """
    return raw.get(key) if isinstance(raw, dict) else None


def record(routines_home: str | Path, slug: str, *, fields: list[str], before: object,
           after: object, actor: str = OPERATOR, via: str = "", message: str = "") -> None:
    """Append one row for a config write that has ALREADY landed. Never raises.

    `fields` is the applied-field list the writer reports (R102's list, so the log cannot claim
    a key the endpoint ignored). `before`/`after` are the whole raw mappings; the row keeps only
    the named keys' values, because a full copy per write would make the file unreadable and the
    keys nobody touched are in the previous row anyway.
    """
    try:
        changes = {key: {"from": _value(before, key), "to": _value(after, key)}
                   for key in fields}
        append_jsonl(path(routines_home), {
            "ts": now_iso(), "routine": str(slug), "actor": str(actor),
            "via": str(via), "fields": list(fields), "changes": changes,
            "message": str(message)})
    except Exception:       # a lost audit line must never cost the operator his change
        log.warning("could not record a config change for %s", slug, exc_info=True)


def record_grant_decision(routine_dir: Path, before: dict, after: dict,
                          updates: dict) -> None:
    """Record one grant DECISION — the second door into routine.yaml, and the only one a
    deny-forever takes (`config.routine.record_grants`).

    Its own function rather than a `record` call at that site: the message has to spell each
    row as allow/deny for a reader who will never see the booleans, and `config/routine.py` is
    a size-governed module whose subject is the config's SHAPE, not its audit trail.
    """
    record(Path(routine_dir).parent, Path(routine_dir).name, fields=["grants"],
           before={"grants": before}, after={"grants": after}, via="grant decision",
           message=", ".join(f"{k}={'allow' if v else 'deny'}"
                             for k, v in sorted(updates.items())))


def rows(routines_home: str | Path, slug: str = "") -> list[dict]:
    """Every recorded change, oldest first — all of them, or one routine's.

    An unreadable or absent file is NO ROWS, never an error: a bleed check asking "who
    authorized this" must be able to say "nothing recorded it" and carry on, which is exactly
    the answer it had for `bina`.
    """
    # Read through the canonical reader of the writer this module appends with
    # (`paths.append_jsonl`, whose contract names it): it splits on the newline byte alone and
    # decodes with `errors="replace"`, so a value carrying U+2028 is not cut into two
    # unparseable fragments and an undecodable byte spoils only its own row. A hand-rolled
    # `read_text().splitlines()` loop did both, and `read_text` raises `UnicodeDecodeError` —
    # a `ValueError`, not an `OSError` — which escaped the guard and broke the promise above.
    return [row for row in read_jsonl(path(routines_home))
            if isinstance(row, dict)
            and (not slug or str(row.get("routine") or "") == slug)]


def provenance(routines_home: str | Path, slug: str, field: str) -> dict | None:
    """The NEWEST recorded change to `slug`'s `field`, or None when nothing recorded one.

    The reading a bleed check wants: it has found that an authority key moved and needs to say
    "granted by the operator on the routine page at 14:02" instead of "changed". None is the
    honest answer for a change that predates this log or that bypassed every recorded writer —
    and it is a DIFFERENT answer from drift, which is the whole point.
    """
    for row in reversed(rows(routines_home, slug)):
        if field in (row.get("fields") or []):
            return row
    return None
