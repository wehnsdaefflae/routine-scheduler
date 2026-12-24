"""UI interaction traces — evidence for the improve-ui improvement lens.

The frontend batches lightweight events (view navigations, control clicks by label,
error toasts, stream reconnects) to POST /api/ui-trace; they land as daily JSONL under
routines_home/.ui-traces/ (a dot-dir the registry scan ignores), where the routine-improver's
improve-ui lens (and the self-audit's evidence pass) read them. Values are truncated here so
no free-text user content grows unbounded; files beyond the retention window are pruned
on write.

A row carries THREE time fields, because its readers infer friction from inter-event timing
and that inference is only as good as what the store preserves (F577):
  `ts`        when the event happened — the browser's own clock, per event;
  `received`  when the batch carrying it reached the server — shared by a whole flush;
  `ts_src`    which clock `ts` came from: `client`, `server` (none was sent), or `skew` (one
              was sent and was not credible, so `ts` fell back to `received` and the claim is
              kept under `ts_claimed`).
`ts` was the flush time before F577 — one `now` per POST — which quantised every interval
inside a 5 s flush window (or a whole `pagehide` tail) to zero and manufactured co-occurrence
between events that merely shared a batch. Rows written then carry `ts` alone, so a reader
takes `received`/`ts_src` with `.get` and treats a row without `ts_src` as batch-stamped.

THREE of the kinds are DURATIONS rather than events, and they are why a "where is the console
slow" question can be answered from this store at all (F858, F861). `render` is the one that
covers what this console mostly IS: a hash router, where only the first page load of a session
fires `load` and every navigation after it swaps `#view`'s children in place (752 `nav` rows
against roughly one page load per session over the 14-day window to 2026-11-09). It carries the
milliseconds from the `hashchange` until `#view` stops changing, per navigation — a view can
feel slow while every one of its requests is fast, which neither of the two below would see.
`slow` is one row per request
that took longer than the tracer's floor, carrying the endpoint (query string stripped — it
can hold what the operator typed), the milliseconds, the HTTP status and the concurrent
stream count. `load` is one row per page load, carrying the browser's own Navigation Timing
milestones. Before them the store held 2,016 clicks and 819 navigations over its whole
retention window and not one number: `freeze` reads the Long Tasks API, which fires for work
that BLOCKS the main thread, and time spent waiting on a request blocks nothing — so a
console that is slow because its requests are slow produced no row (0 `freeze` rows in 14
days). The server's own `slow_requests` deque (`web/app.py`) is last-50, in RAM — a restart
erases it — and `/api/debug/slow` takes the operator's primary token, so no run may read it.
"""

from __future__ import annotations

import datetime as dt
import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from rsched.core.paths import append_jsonl

log = logging.getLogger("rsched.traces")
router = APIRouter(tags=["traces"])

#: The allowlist — an event whose kind is not here is dropped at ingestion, so the store can
#: never grow a field nobody reads. `slow` and `load` are the two DURATION kinds (F858): the
#: only rows any latency question can be answered from. `run-question` is the run page's own
#: diagnostic (`views/run.js`, F93): whether and when a blocking question actually REACHED the
#: surface the operator reads, which the question ledger cannot tell from its own records — it
#: was emitted from 2026-07-17 and missing here for 115 days, so every one of those rows was
#: discarded with a 200 (F860). `tests/test_trace_kinds_agree.py` now pins the two lists
#: together in both directions, because they live 100 lines apart in two languages.
KINDS = ("nav", "click", "submit", "error", "reconnect", "freeze", "slow", "load",
         "run-question", "render")
MAX_BATCH = 100
MAX_FIELD = 200
KEEP_DAYS = 14
MAX_TS_CHARS = 40          # an ISO instant with milliseconds and an offset fits in ~30

# F577 — how far a CLIENT's own event time may sit from the moment the server received the
# batch and still be trusted. The window is deliberately ASYMMETRIC, because the two
# directions mean opposite things:
#   LAG (the client stamp is OLDER than the receive stamp) is the normal case — an event is
#   queued and flushed up to 5 s later, a backgrounded tab's flush timer is throttled to
#   roughly once a minute, and the `pagehide` flush can carry a whole session's tail. So
#   lateness of many minutes is ordinary traffic, not a broken clock. An hour is far beyond any
#   flush window while still far short of a clock wrong by days, by a timezone, or unset.
#   LEAD (the client stamp is in the FUTURE of the receive stamp) cannot legitimately happen at
#   all: the event precedes the POST that carries it. The only slack needed covers a clock off
#   by seconds plus flight time, so a minute is already generous — anything more is a wrong
#   clock, which is exactly what we must not silently adopt as the friction signal's time base.
# A stamp outside the window is neither trusted nor dropped: the row keeps the server's stamp
# and records that it fell back (`ts_src`), so a skewed client is measurable instead of silent.
MAX_TS_LAG_S = 3600
MAX_TS_LEAD_S = 60


class TraceEvent(BaseModel):
    kind: str
    view: str = ""
    target: str = ""
    detail: str = ""
    #: When the event HAPPENED, by the browser's clock (trace.js stamps it in `trace()`). The
    #: field has to exist here or the schema drops it: that silent drop is what made every
    #: recorded time a flush time (F577). Empty = a client that sends none.
    ts: str = ""


class TraceBatch(BaseModel):
    events: list[TraceEvent] = Field(max_length=MAX_BATCH)


def traces_dir(server):
    return server.routines_home / ".ui-traces"


def _prune(d) -> None:
    # UTC, matching the day-file names below (now.strftime over an aware UTC now)
    cutoff = (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
    for p in d.glob("*.jsonl"):
        if p.stem < cutoff:
            p.unlink(missing_ok=True)


def _stamp(raw: object, received: dt.datetime) -> dict[str, str]:
    """The time fields of ONE record — never of a batch (F577).

    `ts` is when the event happened, `received` is when the batch carrying it arrived, and
    `ts_src` names the clock `ts` came from: `client` (the browser's own stamp, credible), or
    `server` (no stamp was sent — a server-originated trace, or a pre-F577 client), or `skew`
    (one was sent and is not credible, so the row falls back to the server's stamp and keeps
    the claim under `ts_claimed` — how far off the client is stays measurable instead of
    disappearing into a silent fallback).

    Resolution is milliseconds, not seconds: the signal these rows exist for is a burst of
    clicks within a second, which a whole-second stamp quantises away just as the batch stamp
    did.
    """
    server = received.isoformat(timespec="milliseconds")
    fields = {"ts": server, "received": server, "ts_src": "server"}
    text = str(raw or "")[:MAX_TS_CHARS]
    if not text:
        return fields
    try:
        when = dt.datetime.fromisoformat(text)
    except ValueError:
        when = None
    # A naive stamp is a wall clock in an unknown zone, which is no instant at all.
    credible = (when is not None and when.tzinfo is not None
                and -MAX_TS_LEAD_S <= (received - when).total_seconds() <= MAX_TS_LAG_S)
    if when is None or not credible:
        return fields | {"ts_src": "skew", "ts_claimed": text}
    return fields | {"ts": when.isoformat(timespec="milliseconds"), "ts_src": "client"}


def _append(server, records: list[dict]) -> int:
    """Append vetted trace records to today's day file; returns the count written.

    The receive time is a property of the BATCH and is recorded as one (`received`); the event
    time is a property of each RECORD and is taken from each record. Stamping every row of a
    flush with one `now` is what made the store blind to its own subject (F577): every interval
    inside a 5 s flush window — or inside a whole `pagehide` tail — collapsed to zero.

    The day FILE still follows the server clock, because `_prune` compares file stems against a
    server-side cutoff: letting a client stamp pick the file would let a wrong clock write one
    that is pruned on arrival, or never.
    """
    received = dt.datetime.now(dt.UTC)
    rows = [{
        **_stamp(r.get("ts"), received),
        "kind": str(r.get("kind", ""))[:MAX_FIELD],
        "view": str(r.get("view", ""))[:MAX_FIELD],
        "target": str(r.get("target", ""))[:MAX_FIELD],
        "detail": str(r.get("detail", ""))[:MAX_FIELD],
    } for r in records]
    if not rows:
        return 0
    d = traces_dir(server)
    try:
        append_jsonl(d / f"{received.strftime('%Y%m%d')}.jsonl", *rows)
        _prune(d)
    except OSError as exc:
        # Tracing must never take its caller down, but a dead trace store shouldn't be
        # silent either — and the count must be honest.
        log.warning("ui-trace write failed: %s", exc)
        return 0
    return len(rows)


def record_slow_request(state, entry: dict) -> None:
    """Record one slow request BOTH ways — the other half of the client's `slow` kind.

    The client's `slow` rows say how long a request took as the BROWSER saw it: queueing on the
    ~6-connections-per-origin ceiling, the network, and the server, with no way to separate
    them. This row is the server's own elapsed for the same endpoint, so the two can be
    subtracted — and it is the only one that exists when nobody had a tab open.

    It is written because the in-RAM record is not evidence. `web/app.py` keeps the last 50 in a
    deque and `/api/debug/slow` reads it, but the deque dies with the process — and this daemon
    restarts several times a week for its own releases — while that endpoint takes the
    operator's primary token, so no run may read it either. The log WARNING survives only as
    long as the container's stdout. The morning-after question ("which endpoint was slow, and
    was the server or the browser the cost") therefore had no answerable store, which is exactly
    the gap the three duration kinds were added to close.

    The kind stays `slow` and the VIEW is what distinguishes the two sides (`server` against a
    real view name), so every existing reader folds these rows with no change, and `detail`
    keeps the leading `<n>ms` shape those readers parse. `in_flight` is carried because a slow
    request with nothing else in flight is a slow HANDLER, while one of thirty is CONTENTION —
    the distinction that took a stack sample to make on 2026-09-12.

    And `in_flight 0` turned out to be the case neither half explains: 33 of 79 such rows
    (2026-11-12, R3363) were recorded with no other HTTP request being served and still took a
    median 2,700 ms, 24 of them on `/api/health/blocked`, whose handler measures 1.4 ms warm.
    The count can go no further by construction — an http middleware never sees a websocket
    scope, so a 0 refutes HTTP queueing and says nothing about streams, engine work or pytest
    workers. So the row now also names the SELF-SAMPLE taken while that request was still in
    flight (`sample`, a file under `.control/slow-samples/` — `web/diagnostics/slowsample.py`),
    which carries both thread pools and every stack. It is a NAME, not the dump: `detail` is clipped
    to `MAX_FIELD` and parsed by regex downstream (`_ms`, `_in_flight` in self-audit's
    `ui_trace_audit.py`), and it goes LAST so both of those keep matching. A row without one is
    written exactly as before, which is every row the cooldown deduplicated.
    """
    state.slow_requests.appendleft(entry)
    ms = round(float(entry.get("seconds") or 0) * 1000)
    sample = str(entry.get("sample") or "")
    # WHERE the seconds went, in the DURABLE row (F906). The deque and the log carry the phases
    # already, but both die with the process — and this row is the only evidence a later run can
    # read, which is the whole reason the row exists. The clause is appended, never interpolated
    # into an existing one, and `sample` stays LAST: both downstream readers are anchored
    # regexes (`^\d+ms`, `in_flight (\d+)`), so an added clause cannot move what they match.
    dominant = str(entry.get("dominant") or "")
    # The SPANS decide whether the clause is written, never the word: a request whose spans
    # explain too little of its elapsed time is deliberately left unattributed, and dropping its
    # numbers with the word is what makes such a row unfalsifiable — it then reads exactly like
    # a request nothing measured. `first_byte` is carried too, because it is the one stamp that
    # exists for every real request and so the only span a reader can check the others against.
    spans = " ".join(f"{name} {entry[key]}ms" for name, key in
                     (("pre", "pre_ms"), ("app", "app_ms"), ("send", "send_ms"),
                      ("first_byte", "first_byte_ms"))
                     if entry.get(key) is not None)
    phases = ""
    if spans:
        phases = f", mostly {dominant} ({spans})" if dominant else f", unattributed ({spans})"
    elif dominant:
        phases = f", mostly {dominant}"
    record_server_trace(state.server, kind="slow", target=str(entry.get("path") or ""),
                        detail=f"{ms}ms, {entry.get('method') or '?'}, "
                               f"in_flight {entry.get('in_flight')}" + phases
                               + (f", sample {sample}" if sample else ""))


def record_server_trace(server, *, kind: str, target: str = "", detail: str = "",
                        view: str = "server") -> None:
    """A SERVER-originated trace event, appended to the same day file the browser batches
    land in — one evidence stream for the audits. First use: `stream-close` (F175), so client
    `reconnect` traces can be matched against what the server saw at the same moment.
    """
    _append(server, [{"kind": kind, "view": view, "target": target, "detail": detail}])


@router.post("/ui-trace")
def ingest(request: Request, body: TraceBatch) -> dict:
    server = request.app.state.server
    return {"recorded": _append(server, [ev.model_dump() for ev in body.events
                                         if ev.kind in KINDS])}
