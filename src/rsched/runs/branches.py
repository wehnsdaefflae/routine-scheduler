"""Conversation BRANCHES: fork a conversation at a turn, hand a branch's result back, and read
what became of each branch.

A branch is a NEW conversation that starts from its parent's config and a copy of the transcript
up to the fork point, so it reasons with the same history and cannot mutate the original. It
never merges transcripts: its result returns as a HAND-BACK (`handback.py`) — a summary plus its
artefacts, filed into the parent as one inbox message. Whether a branch has handed back is READ
from that message, queued or consumed, never stored a second time.
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.ids import now_iso, run_ts
from rsched.core.paths import atomic_write, atomic_write_json, atomic_write_yaml, read_yaml
from rsched.messages import inbox

from . import handback
from .rewind import cut_index_for_turn
from .transcript import read_events

log = logging.getLogger("rsched.runs.branches")

#: Copied wholesale, so the history the branch inherits still resolves: a transcript naming
#: `attachments/x.png` with no such file is a broken history. `artifacts/` is absent on purpose —
#: a branch hands back what IT produced, and copying the parent's would return the parent its own.
COPIED_TREES = ("state", "attachments")
COPIED_FILES = ("main.md", "instruction.md", "tuning.yaml")

#: The inbox `via` a hand-back travels under. LIVE, so the parent's next reply consumes it, but
#: not a user's: it never wakes the parent and never counts as the person having spoken.
HANDBACK_VIA = "branch"


def _claim_branch_dir(conversations_home: Path, parent_slug: str) -> tuple[str, Path]:
    """`<parent>-b<n>` for the first free n, claimed by CREATING its directory.

    The mkdir is the claim: two forks submitted at once must not both pick the same n and
    write over each other. The lineage stays readable in the directory name.
    """
    conversations_home.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        slug = f"{parent_slug}-b{n}"
        try:
            (conversations_home / slug).mkdir()
        except FileExistsError:
            n += 1
            continue
        return slug, conversations_home / slug


def _without_usage(event: dict) -> dict:
    """One copied transcript event without its telemetry: the parent already accounted for that
    spend, and the branch's meters must report what the BRANCH cost.
    """
    return {k: v for k, v in event.items() if k != "usage"}


def fork_conversation(server: ServerConfig, *, parent_dir: Path, parent_slug: str,
                      at_turn: int, name: str = "") -> dict:
    """Fork `parent_slug` at `at_turn` into a new conversation. Returns
    `{slug, dir, at_turn, kept_events}`.

    The fork point is a clean turn boundary (`rewind.cut_index_for_turn`), so a branch never
    starts from half a turn. Raises ValueError when the parent has no run yet or the turn is not
    in its transcript.
    """
    runs = sorted((d for d in (parent_dir / "runs").iterdir() if d.is_dir()),
                  key=lambda d: d.name, reverse=True) if (parent_dir / "runs").is_dir() else []
    if not runs:
        raise ValueError("this conversation has not run yet — there is nothing to branch from")
    events, _ = read_events(runs[0] / "transcript.jsonl", 0)
    cut = cut_index_for_turn(events, at_turn)
    if cut is None:
        raise ValueError(f"turn {at_turn} is not in this conversation's transcript")

    slug, branch_dir = _claim_branch_dir(server.conversations_home, parent_slug)
    for sub in ("state", "inbox", "attachments", "artifacts"):
        (branch_dir / sub).mkdir(parents=True, exist_ok=True)
    for tree in COPIED_TREES:
        src = parent_dir / tree
        if src.is_dir():
            shutil.copytree(src, branch_dir / tree, dirs_exist_ok=True)
    for fname in COPIED_FILES:
        src = parent_dir / fname
        if src.is_file():
            shutil.copy(src, branch_dir / fname)

    raw = read_yaml(parent_dir / "routine.yaml", {})
    parent_name = str(raw.get("name") or parent_slug)
    # The branch loads under its OWN slug: left as the parent's, both conversations would collide
    # in the runner's slug-keyed active map.
    raw["slug"] = slug
    raw["name"] = name.strip() or f"{parent_name} (branch)"
    raw["description"] = raw["name"]
    raw["parent"] = {"slug": parent_slug, "turn": at_turn, "forked": now_iso()}
    # The WHOLE chain of forks, oldest first: a branch of a branch inherits every cut, and a
    # reply before the immediate fork needs its own bound (`rewind._leg_start`).
    lineage = [row for row in (raw.get("lineage") or [])
               if isinstance(row, dict) and isinstance(row.get("turn"), int)]
    raw["lineage"] = [*lineage, {"slug": parent_slug, "turn": at_turn}]
    atomic_write_yaml(branch_dir / "routine.yaml", raw)

    ts = run_ts()
    run_dir = branch_dir / "runs" / ts
    run_dir.mkdir(parents=True)
    kept = [_without_usage(e) for e in events[: cut + 1]]
    # The header names the run, and every read model keys off it. `lineage` rides beside
    # `branched_from` because the header is what `rewind` reads; the copied events keep their
    # turn numbers, so an inherited fork turn still names the same event.
    kept[0] = {**kept[0], "run_id": f"{slug}:{ts}", "routine": slug,
               "branched_from": {"slug": parent_slug, "turn": at_turn},
               "lineage": list(raw["lineage"])}
    atomic_write(run_dir / "transcript.jsonl",
                 "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in kept))
    # A TERMINAL status makes the branch resumable: its first message takes the ordinary resume
    # path and replays this transcript, so a branch is no special case in the engine.
    atomic_write_json(run_dir / "status.json",
                      {"state": "finished", "outcome": "ok", "turn": at_turn,
                       "started": now_iso(), "updated": now_iso(), "usage": {"in": 0, "out": 0},
                       "elapsed_s": 0})
    atomic_write(run_dir / "result.md",
                 f"Branched from **{parent_name}** (`{parent_slug}`) at turn {at_turn}. "
                 f"The history up to that point is this conversation's; anything after it is "
                 f"the other branch's and is not visible here.")
    log.info("branch: forked %s at turn %d -> %s (%d events)", parent_slug, at_turn, slug,
             len(kept))
    return {"slug": slug, "dir": branch_dir, "at_turn": at_turn, "kept_events": len(kept)}


def hand_back(server: ServerConfig, *, branch_dir: Path, slug: str, summary: str) -> dict:
    """Deliver a branch's result to its parent: its artefacts copied into the parent's
    `artifacts/from-branch-<slug>/`, and one inbox message carrying the summary and naming them.
    Returns `{parent, copied, message}`.

    Delivery does not wake the parent; its next reply drains the message (`HANDBACK_VIA`).
    Raises ValueError when the conversation is not a branch or its parent is gone.
    """
    raw = read_yaml(branch_dir / "routine.yaml", {})
    parent = raw.get("parent") or {}
    parent_slug = str(parent.get("slug") or "")
    if not parent_slug:
        raise ValueError("this conversation is not a branch — it has no parent to hand back to")
    parent_dir = server.conversations_home / parent_slug
    if not (parent_dir / "routine.yaml").is_file():
        raise ValueError(f"the parent conversation {parent_slug!r} no longer exists")

    paths = handback.collect(branch_dir / "artifacts", parent_dir, handback.BRANCH, slug)
    name = str(raw.get("name") or slug)
    text = handback.text(
        headline=f"[branch handed back] The branch “{name}” ({slug}) handed its result "
                 "back to you.",
        summary=summary, paths=paths,
        follow_on="This is a hand-back, not a merge: the branch's conversation stays its own. "
                  "Take what is useful from the summary and the files, and tell me what you "
                  "make of it.")
    # `handback` carries the FACTS of the delivery beside the prose: the parent's chat renders a
    # hand-back card from them and never parses the sentence for file names.
    inbox.file_message(parent_dir, text, via=HANDBACK_VIA, name=f"branch-{slug}-{run_ts()}",
                       extra={"handback": {"slug": slug, "name": name, "paths": list(paths)}})
    log.info("branch: %s handed back to %s (%d artefacts)", slug, parent_slug, len(paths))
    return {"parent": parent_slug, "copied": len(paths), "message": text}


def _message_via(path: Path) -> str:
    """One inbox message's `via`, or "" when the file is unreadable or not a message. Never
    raises: anything can sit in that directory, and this feeds a page.
    """
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(row.get("via") or "") if isinstance(row, dict) else ""


def handed_back(parent_dir: Path, slug: str) -> bool:
    """Has branch `slug` handed back to the conversation at `parent_dir`?

    True when a `via: branch` message named `branch-<slug>-<ts>` is still queued in the parent's
    inbox or archived in one of its runs' `consumed/` directories. Matched on the name and the
    via, never on the message text, which is the branch's own prose.
    """
    stem = f"branch-{slug}-"
    queued = parent_dir / "inbox"
    if queued.is_dir():
        for path in queued.glob(f"{stem}*"):
            if _message_via(path) == HANDBACK_VIA:
                return True
    runs = parent_dir / "runs"
    if runs.is_dir():
        # newest first: a hand-back is usually recent
        for run in sorted(runs.iterdir(), reverse=True):
            consumed = run / "consumed"
            if not consumed.is_dir():
                continue
            for path in consumed.glob(f"{stem}*"):
                if _message_via(path) == HANDBACK_VIA:
                    return True
    return False


def live_fields(registry_rows: dict, slug: str) -> dict:
    """`state` and `updated` for one conversation, from the `slug -> row` listing the caller
    already holds — no filesystem read of its own. A slug the listing does not carry (a branch
    whose directory was deleted) reads as `new` with no stamp.
    """
    row = registry_rows.get(slug) or {}
    return {"state": str(row.get("state") or "new"), "updated": str(row.get("updated") or "")}


def branch_row(base: dict, parent_dir: Path, registry_rows: dict) -> dict:
    """One branch's lineage row: `base` (slug, name, fork turn) plus what became of it — its
    live `state`, when it last moved, and whether it has handed back.
    """
    slug = str(base.get("slug") or "")
    return {**base, **live_fields(registry_rows, slug),
            "handed_back": handed_back(parent_dir, slug)}
