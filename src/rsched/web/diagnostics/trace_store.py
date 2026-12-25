"""The console's interaction traces on disk: one JSONL file per UTC day under
`<routines_home>/.ui-traces/` (a dot-dir the registry scan ignores), `KEEP_DAYS` of them.

A row's `ts` is when the event happened, `received` when its batch arrived, `ts_src` the clock
`ts` came from. Most kinds are events; three are durations, `<n>ms` first in `detail`: `slow`
(one request, as the browser or, under view `server`, the server timed it), `load` (one page
load) and `render` (one navigation, until the view stops changing).
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Iterable
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.paths import append_jsonl

log = logging.getLogger("rsched.traces")

#: Every text field is cut to this, so no free text grows the store unbounded.
MAX_FIELD = 200
KEEP_DAYS = 14
MAX_TS_CHARS = 40          # an ISO instant with milliseconds and an offset fits in ~30

# How far a client's event time may sit from the receive time and still be trusted. Lateness is
# ordinary (a queued flush, a throttled background tab, a whole session's tail sent on
# `pagehide`); an event from the future is only ever a wrong clock, so that side gets seconds.
MAX_TS_LAG_S = 3600
MAX_TS_LEAD_S = 60


def traces_dir(server: ServerConfig) -> Path:
    return server.routines_home / ".ui-traces"


def _prune(d: Path) -> None:
    """Drop the day files past the retention window, by the same UTC clock that names them."""
    cutoff = (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
    for p in d.glob("*.jsonl"):
        if p.stem < cutoff:
            p.unlink(missing_ok=True)


def _stamp(raw: object, received: dt.datetime) -> dict[str, str]:
    """The time fields of one record. `ts_src` is `client` (the browser's stamp, credible),
    `server` (none was sent) or `skew` (one was sent and is not credible: `ts` falls back to
    `received` and the claim is kept as `ts_claimed`, so a wrong clock stays measurable).

    Milliseconds, because readers infer friction from bursts of clicks inside one second.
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


def append(server: ServerConfig, records: Iterable[dict]) -> int:
    """Append one batch to today's file; returns how many rows were written, 0 when the store
    cannot be written: tracing never takes its caller down.

    `received` belongs to the batch and `ts` to each record, or every interval inside one flush
    would read as zero. The server's clock names the file, because `_prune` compares names to it.
    """
    received = dt.datetime.now(dt.UTC)
    rows = [{**_stamp(r.get("ts"), received),
             **{key: str(r.get(key, ""))[:MAX_FIELD]
                for key in ("kind", "view", "target", "detail")}} for r in records]
    if not rows:
        return 0
    d = traces_dir(server)
    try:
        append_jsonl(d / f"{received.strftime('%Y%m%d')}.jsonl", *rows)
        _prune(d)
    except OSError as exc:
        log.warning("ui-trace write failed: %s", exc)
        return 0
    return len(rows)


def record_server_trace(server: ServerConfig, *, kind: str, target: str = "", detail: str = "",
                        view: str = "server") -> None:
    """Append one event the server saw, beside the browser's own, so a reader can match the two
    sides of the same moment.
    """
    append(server, [{"kind": kind, "view": view, "target": target, "detail": detail}])
