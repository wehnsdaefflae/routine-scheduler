"""The seam every model call passes through: its lifecycle is recorded, its usage priced, and a
hard failure cools its provider.

`EndpointRegistry.get` hands out an `InstrumentedEndpoint` around each adapter. A call emits
`started`, an `attempt` per retry, then `finished` or `failed` to one process-global sink (None:
nothing is recorded). Bookkeeping is out of band: the wrapper returns the adapter's own
`Completion` with its usage priced, re-raises its exception, never touches `messages`, and a
sink that raises never breaks the call.
"""

from __future__ import annotations

import contextlib
import json
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any, Protocol

from rsched.core.ids import now_iso

from . import failover
from .base import DEFAULT_TIMEOUT, ChatEndpoint, Completion, EndpointError, Message
from .catalog import prices
from .transport import Reporter, reporting_attempts

#: Task kinds whose prompt is a CONVERSATION — the only ones a cache breakpoint can pay for.
#: Every other call is one-shot: its prefix is never sent again, so a cache write is pure
#: surcharge. Derived here, where the kind of every completion is known, not at each call site.
CACHEABLE_KINDS = frozenset({"turn"})


class Sink(Protocol):
    """Where lifecycle records go: the daemon's task centre, or an engine process's sidecar."""

    def record(self, rec: dict) -> None: ...


class _Answer(Protocol):
    """What an observed call returns: a `Completion`, or a decision model's `Decision`."""

    usage: dict
    provider: str


def make_record(phase: str, *, id: str, endpoint: str, model: str, purpose: str,
                kind: str | None = None, process_id: str | None = None,
                usage: dict | None = None, provider: str | None = None,
                error: str | None = None) -> dict:
    """One lifecycle line. The descriptive fields ride every phase, so a record is
    self-describing even when an earlier phase's event was dropped by a full bus queue.
    """
    rec: dict = {"id": id, "phase": phase, "ts": now_iso(), "endpoint": endpoint,
                 "model": model, "purpose": purpose}
    if kind:
        rec["kind"] = kind
    if process_id:
        rec["process_id"] = process_id
    if usage is not None:
        rec["usage"] = usage
    if provider:
        rec["provider"] = provider
    if error is not None:
        rec["error"] = error
    return rec


class FileSink:
    """An engine process's sink: each record appended as one JSON line to a sidecar the daemon
    tails. A lock keeps parallel child-run threads, which share the sink, from interleaving
    lines; the file opens lazily, so a run with no model call writes none.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._fh: IO[str] | None = None

    def record(self, rec: dict) -> None:
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with self._lock:
            if self._fh is None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._fh = self.path.open("a", encoding="utf-8", buffering=1)
            self._fh.write(line)
            self._fh.flush()

    def close(self) -> None:
        with self._lock:
            if self._fh is not None:
                with contextlib.suppress(OSError):
                    self._fh.close()
                self._fh = None

    def __del__(self) -> None:
        # The engine never closes its sink at exit; every record is already flushed, so this
        # only releases the handle of a sink that was replaced.
        try:
            self.close()
        except Exception:
            pass


_sink: Sink | None = None

#: The calls this process STARTED and has not terminated, id → its `started` record. A call can
#: die without unwinding (a daemon thread killed at process exit), which would leave a task
#: running forever; a caller that gives up terminates them with `abandon_open_calls`.
_open: dict[str, dict] = {}
_open_lock = threading.Lock()


def set_sink(sink: Sink | None) -> None:
    """Install the process-global sink, once at boot. The open calls are forgotten with the old
    one: a new sink observes a new process's calls.
    """
    global _sink  # noqa: PLW0603 — the one process-global seam, set once at boot by design
    _sink = sink
    with _open_lock:
        _open.clear()


def note_started(rec: dict) -> None:
    """Register a `started` record as an OPEN call. Public for a caller describing a call the
    wrapper never started.
    """
    cid = rec.get("id")
    if cid:
        with _open_lock:
            _open[cid] = dict(rec)


def _note_terminal(cid: str) -> None:
    with _open_lock:
        _open.pop(cid, None)


def abandon_open_calls(*, error: str, purpose: str | None = None) -> int:
    """Write a `failed` record for every call still open and return how many — how a caller
    abandoning work keeps the books honest without knowing the call ids. Idempotent; `purpose`
    narrows it to that kind of work.
    """
    sink = _sink
    if sink is None:
        return 0
    with _open_lock:
        victims = [rec for rec in _open.values()
                   if purpose is None or rec.get("purpose") == purpose]
        for rec in victims:
            _open.pop(rec["id"], None)
    for rec in victims:
        _emit(sink, make_record("failed", id=rec["id"], endpoint=rec.get("endpoint", ""),
                                model=rec.get("model", ""), purpose=rec.get("purpose", ""),
                                kind=rec.get("kind"), process_id=rec.get("process_id"),
                                error=error[:300]))
    return len(victims)


def _emit(sink: Sink, rec: dict) -> None:
    """Recording must never break a real model call (a full disk, a slow subscriber)."""
    try:
        sink.record(rec)
    except Exception:
        pass


def _attempt_reporter(sink: Sink, common: dict[str, Any]) -> Reporter:
    """The retry loop's reporter for ONE call. An `attempt` record is the same call — same id —
    on its next try: `attempt` is the try now starting, `after` what ended the previous one,
    `retry_in` the wait before this one.
    """
    def report(attempt: int, tries: int, error: BaseException, retry_in: float) -> None:
        rec = make_record("attempt", **common)
        rec.update(attempt=attempt + 1, tries=tries, after=str(error)[:300], retry_in=retry_in)
        _emit(sink, rec)
    return report


def _recorded[A: _Answer](call: Callable[[], A], sink: Sink, common: dict[str, Any],
                          price: Callable[[A], None]) -> A:
    """Run `call` with its lifecycle written to `sink`; `price` stamps the answer before the
    `finished` record carries its usage.
    """
    started = make_record("started", **common)
    note_started(started)
    _emit(sink, started)
    try:
        with reporting_attempts(_attempt_reporter(sink, common)):
            answer = call()
    except BaseException as exc:
        _note_terminal(common["id"])
        _emit(sink, make_record("failed", **common, error=str(exc)[:300]))
        raise
    _note_terminal(common["id"])
    price(answer)
    _emit(sink, make_record("finished", **common, usage=answer.usage,
                            provider=answer.provider or None))
    return answer


def _observed[A: _Answer](call: Callable[[], A], *, endpoint: str, model: str, purpose: str,
                          kind: str | None, routines_home: Path | None) -> A:
    """Run `call`: its usage priced, its exception re-raised, its lifecycle recorded when a sink
    is set. With none set nothing is built for a record, so an unobserved call costs nothing.
    """
    def price(answer: A) -> None:
        prices.price_usage(routines_home, endpoint, model, answer.usage)

    sink = _sink
    if sink is None:
        answer = call()
        price(answer)
        return answer
    # No `process_id`: the daemon stamps it on the way into the task centre.
    common = {"id": uuid.uuid4().hex[:12], "endpoint": endpoint, "model": model,
              "purpose": purpose, "kind": kind}
    return _recorded(call, sink, common, price)


class InstrumentedEndpoint:
    """A transparent wrapper over an adapter: same `Completion`, same exceptions, every standard
    keyword forwarded; adapter-specific attributes fall through to the wrapped endpoint.
    """

    def __init__(self, inner: ChatEndpoint, routines_home: Path | None = None):
        self._inner = inner
        # where the price cache lives; None leaves a completion priced only by a reported bill
        self._home = routines_home

    @property
    def name(self) -> str:
        return self._inner.name

    def __getattr__(self, item: str) -> Any:
        # Reached only for a name this object lacks; its own two must never recurse into here.
        if item in ("_inner", "_home"):
            raise AttributeError(item)
        return getattr(self._inner, item)

    def complete(self, messages: list[Message], *,
                 model: str, schema: dict | None = None,
                 effort: str | None = None, max_tokens: int | None = None,
                 timeout: int = DEFAULT_TIMEOUT,
                 temperature: float | None = None,
                 purpose: str | None = None,
                 kind: str | None = None) -> Completion:
        """The adapter's completion. `purpose` and `kind` describe the call in its records and
        never reach the adapter; `kind` decides whether the prompt is cacheable.
        """
        def call() -> Completion:
            try:
                return self._inner.complete(messages, model=model, schema=schema, effort=effort,
                                            max_tokens=max_tokens, timeout=timeout,
                                            temperature=temperature,
                                            cacheable=kind in CACHEABLE_KINDS)
            except EndpointError as exc:
                self._mark_health(exc, model)
                raise

        return _observed(call, endpoint=self._inner.name, model=model,
                         purpose=purpose or "LLM call", kind=kind, routines_home=self._home)

    def _mark_health(self, exc: EndpointError, model: str) -> None:
        """Cool the provider when the adapter's own retries were exhausted on a retryable-class
        failure. A deterministic one (a bad key, a malformed request) is a CONFIG error, and
        cooling it would outlast the fix. A model abandoned mid-turn is cooled by the engine
        regardless.
        """
        if exc.retryable:
            failover.mark_failed(self._inner.name, model,
                                 cooldown_s=failover.cooldown_for(exc),
                                 durable=failover.durable_for(exc))


def observe_call[A: _Answer](call: Callable[[], A], *, endpoint: str, model: str, purpose: str,
                             kind: str) -> A:
    """Run a transport call that is not a chat completion — a decision model's — under the same
    lifecycle, so it shows like any other model call.

    A decision model is configured apart from the catalog, so only a bill its provider REPORTED
    prices it; nothing is looked up.
    """
    return _observed(call, endpoint=endpoint, model=model, purpose=purpose, kind=kind,
                     routines_home=None)
