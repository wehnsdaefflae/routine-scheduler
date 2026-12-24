"""A finding or decision AS a hook, and the item record DERIVED from it — F945 step 2.

`item_records.py` kept every row self-audit's `report.json` ever carried, in a store of its own,
because the file is rewritten whole and a row left out of a rewrite was simply gone. That store
was the right fix and the wrong shape: it made the engine a SECOND writer of the same facts the
hook stream already carries for every other mechanism, so "what does this instance know about
F945" had two answers and no single place to ask. From here the hook is the SOURCE — written
first, by the one path that observes the file — and `item-records.json` is a pure fold of the
stream, computed here.

**Two row shapes, and the second one is what keeps the stream small.** A report holds ~700 rows
and is rewritten several times a night, while almost none of those rows CHANGED; carrying each
one every time would add megabytes a day to a stream that is read whole on a cache miss. So an
observation writes an `entry` row only for a row that is new or differs from what the stream
already implies, plus ONE `observed` row naming the ids the report held. `seen`, the departure
stamp and the report's own provenance all fall out of that second row, which is a few bytes per
id rather than a few kilobytes.

**Why the fold and the writer share `_apply`.** The claim this step rests on is that the record
store is a projection, and a projection computed twice is two projections that can disagree —
the defect the unification exists to end. One function applies one hook to the records map; the
rebuild walks the stream with it and the writer walks what it just wrote with it.

**The addressee is the row's own owner.** A finding self-audit wrote against a routine is freight
FOR that routine, exactly as a report addressed to it is, and that is what lets one reader fold
items and reports by recipient. An owner the ledger does not name reads as `triage` — the same
"I cannot name the owner" this instance already has a routing answer for.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.ids import now_iso
from rsched.hooks import store as hookstore
from rsched.hooks.model import Hook, addressee

#: The stream rows this module writes and reads. `item` is the hook SOURCE; `observed` is the
#: one event an item row can carry, and it is about a REPORT rather than about one id.
SOURCE = "item"
OBSERVED = "observed"

#: The statuses that mean work is still owed. A live row's hook stays `open`, so a reader of
#: the stream can fold items and reports by what is outstanding without knowing either
#: vocabulary — the status words themselves stay self-audit's to define.
LIVE = ("open", "in_progress")


def _who(entry: dict) -> str:
    """The addressee of one item row: its owner, the operator, or triage."""
    owner = str((entry or {}).get("owner") or "").strip()
    if not owner:
        return addressee("triage")
    return addressee("operator") if owner == "operator" else addressee("routine", owner)


def entry_hook(*, item_id: str, kind: str, entry: dict, report: dict, ts: str = "",
               left: str = "") -> Hook:
    """The hook one finding or decision IS, carrying the row verbatim.

    `item_id` is passed rather than read out of `entry` because the two legitimately differ:
    the record is keyed by the id upper-cased, while the row keeps whatever case was written
    (one live finding carries a lowercase suffix). Taking the key from the caller is what makes
    the inverse exact instead of nearly exact.

    `left` rides the payload only when the row has already departed, which happens when the
    stream is seeded from records the store already held — a live observation never writes it,
    because a departure is a fact about a REPORT that omitted the row, not about the row.
    """
    payload: dict = {"kind": str(kind or ""), "entry": dict(entry or {}),
                     "report": dict(report or {})}
    if left:
        payload["left"] = left
    status = str((entry or {}).get("status") or "").strip().lower()
    return Hook(id=str(item_id), source=SOURCE, trigger={"kind": "send"},
                addressee=_who(entry), payload=payload, delivery="next_prompt",
                disposition="open" if status in LIVE else "settled",
                origin={"routine": str((report or {}).get("run_id") or "").split(":")[0],
                        "run_id": str((report or {}).get("run_id") or "")},
                ts=ts or now_iso())


def observed_hook(*, ids: list[str], report: dict, ts: str = "") -> Hook:
    """The hook one OBSERVATION of the report is: which ids it held, and whose run wrote it.

    Addressed to triage because it is a fact about the ledger rather than freight for anyone,
    and `settled` for the same reason: nobody owes a reply to an observation.
    """
    return Hook(id="", source=SOURCE, trigger={"kind": "send"}, addressee=addressee("triage"),
                payload={"event": OBSERVED, "ids": [str(i) for i in ids],
                         "report": dict(report or {})},
                delivery="next_prompt", disposition="settled",
                origin={"run_id": str((report or {}).get("run_id") or "")},
                ts=ts or now_iso())


def record_of(hook: Hook) -> dict:
    """The `item-records.json` record one ENTRY hook implies — the inverse's counterpart.

    Key order is the order the store has always written, because the file is read by eye as
    often as by code.
    """
    p = dict(hook.payload)
    return {"kind": str(p.get("kind") or ""), "entry": dict(p.get("entry") or {}),
            "report": dict(p.get("report") or {}), "seen": hook.ts,
            "left": str(p.get("left") or "")}


def _apply(records: dict[str, dict], hook: Hook) -> list[str]:
    """Apply ONE item hook to the records map in place; return the ids that left WHILE LIVE.

    The one place the fold is implemented. An `observed` row is where the store's two derived
    facts come from: every id the report held is seen now (and any departure stamp it carried
    is cleared, because a row that returns has not left), and every recorded row the report
    omitted gets its first departure stamped.
    """
    if hook.payload.get("event") != OBSERVED:
        if hook.id:
            records[hook.id] = record_of(hook)
        return []
    ids = {str(i) for i in (hook.payload.get("ids") or ())}
    if not ids:
        return []                 # an empty or half-written report is not a mass departure
    report = dict(hook.payload.get("report") or {})
    dropped: list[str] = []
    for item_id, record in records.items():
        if item_id in ids:
            record["report"], record["seen"], record["left"] = report, hook.ts, ""
        elif not record.get("left"):
            record["left"] = hook.ts
            if str((record.get("entry") or {}).get("status") or "").strip().lower() in LIVE:
                dropped.append(item_id)
    return dropped


def rebuild(routines_home: Path) -> dict[str, dict]:
    """The whole record store, folded from the hook stream alone.

    This is the derivation the step's claim rests on: if `item-records.json` is a projection,
    folding the stream must give it back. The round trip is pinned per record shape, and a
    test compares this against the live writer's own output.
    """
    records: dict[str, dict] = {}
    for hook in hookstore.read_hooks(routines_home):
        if hook.source == SOURCE:
            _apply(records, hook)
    return records


def observe(routines_home: Path, *, rows: dict[str, tuple[str, dict]], report: dict,
            at: str, seed: tuple[Hook, ...] = ()) -> tuple[dict[str, dict], list[str]]:
    """Write one observation's hooks, then return the records the stream now implies and the
    ids that left while live.

    The order is what makes the hook the source: the stream first, and an I/O failure raising
    out of here so the caller writes no record file it cannot account for. Only a row the
    stream does not already imply is written whole; the `observed` row carries the rest.

    `seed` carries the pre-stream history over, and is written only when the stream holds no
    item row at all — so the one-shot is a no-op from its second call on. It arrives as hooks
    rather than as records because the inverse that builds them (`hooks/iteminv`) reads this
    module: the caller holding both is what keeps them from importing each other. The whole
    fold of the stream happens ONCE per observation, here, and the writer applies what it
    appended to that same map rather than reading it back — a projection computed twice is two
    projections that can disagree.
    """
    records = rebuild(routines_home)
    hooks: list[Hook] = list(seed) if not records else []
    hooks += [entry_hook(item_id=item_id, kind=kind, entry=entry, report=report, ts=at)
              for item_id, (kind, entry) in rows.items()
              if (old := records.get(item_id)) is None
              or old.get("kind") != kind or old.get("entry") != entry]
    hooks.append(observed_hook(ids=sorted(rows), report=report, ts=at))
    dropped: list[str] = []
    for hook in hooks:
        hookstore.write(routines_home, hook)
        dropped += _apply(records, hook)
    return records, dropped
