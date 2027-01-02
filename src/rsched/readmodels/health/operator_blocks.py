"""Which blocked-work rows wait for the OPERATOR, and which are over.

`health.reads.blocked_fleet` says what the fleet owed and did not deliver; this marks each of
its rows with who can clear it. The set is deliberately small, because a badge that is never
dark is no badge. The test is neither "is this bad" nor "is it his fault": can any run, watcher
or cooldown clear this, or does it wait for his hand on the host or on a switch only he holds?
A measurement of a run that happened, and work a routine's own next run will do, stay out.
"""

from __future__ import annotations

from collections.abc import Callable

#: event -> what only the operator can do about it, in the imperative, for the row's own
#: "waiting on you" line. Every key is a `health.vocab.BLOCKED_EVENTS` name: any other could
#: never appear in the fold, and would silently count zero.
OPERATOR_CLEARABLE: dict[str, str] = {
    "backup_stale": "the instance is running unbacked until rsched-backup.service completes — "
                    "read it with `journalctl --user -u rsched-backup`",
    "fire_paused": "scheduling is paused and this routine's due fires are being dropped, not "
                   "deferred — resume scheduling, or accept the loss deliberately",
    "lane_fire_paused": "scheduling is paused and this lane's due fires are being dropped, "
                        "not deferred — resume scheduling, or accept the loss deliberately",
    "oneshot_skipped": "a one-shot was consumed unfired and nothing makes it up — "
                       "re-arm it if that work is still wanted",
    "lane_chain_member_skipped": "a lane names a member that is not a routine in any home, so "
                                 "every fire of that chain skips it — correct the membership",
    "answer_undelivered": "you answered a decision that no run will ever read — deliver it or "
                          "settle it on the Decisions page",
    "data_heavy": "its folders hold a large share of the disk every run writes to, and no run "
                  "removes what an earlier one left — delete what is no longer needed there, "
                  "or tell the routine to",
}

#: event -> what is true once its condition is over, for a `resolved` row's line on the panel.
#: Any condition that can be asked about NOW has one, the operator's or not.
RESOLVED: dict[str, str] = {
    "backup_stale": "a snapshot has completed since — the backup watch reads it current",
    "fire_paused": "scheduling is no longer paused; the skipped fires are gone by design",
    "lane_fire_paused": "scheduling is no longer paused; the skipped fires are gone by design",
    "lane_chain_member_skipped": "no lane names that slug any more, or it is a routine again",
    "answer_undelivered": "the answer has been read by a run, or settled",
    "data_heavy": "its folders hold less than the bar again",
    "obligation_overdue": "the routine holds no obligation past the overdue line any more — "
                          "met, dropped, or now waiting on someone named",
    "process_overhead_high": "its runs under the current recipe read under the fleet bar",
    "migration_due_soon": "no declared MIGRATION marker is inside the warning window any more",
    "migration_expired": "no declared MIGRATION marker is past its expiry any more",
}


def annotate(payload: dict,
             still_holds: Callable[[str, str], bool | None] | None = None) -> dict:
    """`blocked_fleet`'s payload with every row marked, as a fresh dict.

    Each row gains `operator`, and when true `waiting_on_you` — what only he can do. A row
    whose condition `still_holds(event, subject)` KNOWS to be over (False; None is "cannot be
    told", and keeps counting) is `resolved` instead: history on the panel, off the badge.
    `operator_total` counts distinct ROWS, never occurrences — one per thing to go and fix.
    """
    rows = []
    for row in payload.get("rows") or []:
        event = str(row.get("event") or "")
        marked = {**row, "operator": event in OPERATOR_CLEARABLE}
        if still_holds is not None \
                and still_holds(event, str(row.get("subject") or "")) is False:
            marked.update(operator=False, resolved=True,
                          resolved_note=RESOLVED.get(event, "the condition no longer holds"))
        if marked["operator"]:
            marked["waiting_on_you"] = OPERATOR_CLEARABLE[event]
        rows.append(marked)
    return {**payload, "rows": rows,
            "operator_total": sum(1 for row in rows if row["operator"]),
            # A resolved standing condition is not standing: the count says what still holds.
            "standing_rows": sum(1 for row in rows
                                 if row.get("kind") == "standing" and not row.get("resolved")),
            "operator_vocabulary": dict(OPERATOR_CLEARABLE)}
