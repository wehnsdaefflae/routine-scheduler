"""One gate question, asked of a killable child process.

What a gate reads — a routine's run history, the secret store, a Landlock spec, the predicate
itself — could stall on a hung mount, so none of it runs on the daemon's event loop. `ask`
starts `prepare.child_main` in its own process group, hands it the request on a private pipe
and reads one bounded JSON answer under the gate's deadline. However it ends, the group is
killed and the PROCESS's exit awaited, not its pipes', before `ask` returns.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import sys
from pathlib import Path
from typing import Protocol

from rsched.config import RoutineConfig, ServerConfig

from . import GateError
from .prepare import Mode, request

#: The most either output stream of a gate child may carry.
OUTPUT_LIMIT = 16384

_ANSWER_KEYS = frozenset({"version", "decision", "reason"})


class GatedRun(Protocol):
    """What admission needs of the run a fire claimed — the daemon's `ActiveRun`, named by
    shape so the gate does not import the daemon.
    """

    run_id: str
    run_dir: Path
    proc: asyncio.subprocess.Process | None
    cancelled: bool
    user_cancel: bool

    @property
    def background(self) -> bool: ...


def aborted(run: GatedRun) -> bool:
    """True once the fire was cancelled, by a person or the supervisor: it must not become a run."""
    return bool(run.user_cancel or run.cancelled)


def check_abort(run: GatedRun) -> None:
    """Raise when somebody cancelled the fire: an abort is not an unanswered question."""
    if aborted(run):
        raise GateError("gate aborted")


def deadline_error(timeout_s: int) -> GateError:
    """The one wording for a gate out of time, whichever await the deadline interrupted."""
    return GateError(f"gate deadline exceeded ({timeout_s}s, including preparation)")


def _bootstrap_cmd() -> list[str]:
    # -I ignores cwd/PYTHONPATH/site-user injection. Pin the already loaded source tree,
    # not an installed cli which might boot models or resolve a different deployment.
    source = str(Path(__file__).resolve().parents[3])
    code = (
        f"import sys; sys.path.insert(0, {source!r}); "
        "from rsched.scheduling.gates.prepare import child_main; child_main()"
    )
    return [sys.executable, "-I", "-c", code]


class _GateProtocol(asyncio.subprocess.SubprocessStreamProtocol):
    """The stream protocol `create_subprocess_exec` uses, plus the one moment it hides: the
    gate PROCESS exiting.

    `Process.wait()` resolves only once every pipe has closed too, and a descendant that left
    the gate's group (`setsid`) still holds the pipes it inherited after the group is killed —
    so the gate, and the concurrency slot it holds, would outlive its deadline for as long as
    that descendant lives. `exited` is the process alone; closing the transport then lets go
    of whatever such a descendant still holds.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        super().__init__(limit=2 ** 16, loop=loop)   # asyncio's own default stream limit
        self.exited: asyncio.Future[None] = loop.create_future()

    def process_exited(self) -> None:
        super().process_exited()
        if not self.exited.done():
            self.exited.set_result(None)


async def _read(stream: asyncio.StreamReader | None, data: bytearray) -> None:
    if stream is None:
        raise GateError("gate output pipe unavailable")
    while chunk := await stream.read(4096):
        remaining = OUTPUT_LIMIT - len(data)
        data.extend(chunk[:remaining])
        if len(chunk) > remaining:
            raise GateError("gate output exceeded 16 KiB per stream")


def _diagnosis(stderr: bytearray) -> str:
    """What the gate SAID as it died, to fold onto its exit code: ` — <last stderr line>`.

    An exit code alone names no cause, and the sentence that does would otherwise exist only
    in the failed run's `gate-stderr.txt`. The LAST non-empty line, because a traceback ends
    with the exception that caused it; bounded, so a predicate writing prose cannot push a
    reason past the length a decision may record.
    """
    lines = [ln.strip() for ln in stderr.decode("utf-8", "replace").splitlines() if ln.strip()]
    return f" — {lines[-1][:400]}" if lines else ""


def _protocol_breach(value: object, allowed: set[str] | frozenset[str]) -> str:
    """Which clause of the gate protocol this stdout broke — ` — <breach>`, "" when none.

    The first breach only, in the order the clauses are tested. EXTRA keys reject as hard as
    missing ones, which is the reading a predicate author least expects, so it is spelled out.
    """
    if not isinstance(value, dict):
        return f" — stdout was {type(value).__name__}, not a JSON object"
    keys = set(value)
    if missing := sorted(_ANSWER_KEYS - keys):
        return f" — missing {', '.join(missing)}"
    if extra := sorted(keys - allowed):
        return (f" — extra keys not allowed here: {', '.join(extra)[:200]} (the object must "
                f"carry {', '.join(sorted(allowed))} and nothing else)")
    if type(value["version"]) is not int or value["version"] != 1:
        return f" — version was {value['version']!r}, not 1"
    if value["decision"] not in ("run", "skip"):
        return f" — decision was {str(value['decision'])[:60]!r}, not run or skip"
    if not isinstance(value["reason"], str):
        return f" — reason was {type(value['reason']).__name__}, not a string"
    if not 1 <= len(value["reason"].strip()) <= 1000:
        return f" — reason is {len(value['reason'].strip())} characters, not 1 to 1000"
    return ""


async def ask(run: GatedRun, cfg: RoutineConfig, server: ServerConfig, reason: str,
              mode: Mode) -> dict:
    """The answer of one gate child: `{version: 1, decision: run|skip, reason}`, plus `checks`
    and `source` when `mode` is "checks". Raises GateError when the child gave none: an abort,
    the deadline, a non-zero exit, or stdout that is not the protocol.

    While the child lives it is `run.proc`, so an abort of the run reaches it. Its stderr is
    appended to the run's `gate-stderr.txt` (not for the inbox question, which runs nothing).
    """
    payload = request(cfg, server, run_id=run.run_id, reason=reason, mode=mode)
    tasks: list[asyncio.Task] = []
    stdout, stderr = bytearray(), bytearray()
    loop = asyncio.get_running_loop()
    spawn: asyncio.Task[tuple[asyncio.SubprocessTransport, _GateProtocol]] | None = None
    child: tuple[asyncio.SubprocessTransport, _GateProtocol] | None = None
    try:
        async with asyncio.timeout(cfg.run_gate.timeout_s):
            spawn = asyncio.create_task(loop.subprocess_exec(
                lambda: _GateProtocol(loop), *_bootstrap_cmd(),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, start_new_session=True,
            ))
            # Shield the spawn handshake so cancellation cannot lose a live child's PID.
            child = await asyncio.shield(spawn)
            proc = asyncio.subprocess.Process(*child, loop)
            run.proc = proc
            check_abort(run)
            if proc.stdin is None:
                raise GateError("gate configuration pipe unavailable")
            tasks = [asyncio.create_task(_read(proc.stdout, stdout)),
                     asyncio.create_task(_read(proc.stderr, stderr)),
                     asyncio.create_task(proc.wait())]
            proc.stdin.write(payload)
            await proc.stdin.drain()
            proc.stdin.close()
            await asyncio.gather(*tasks)
            check_abort(run)
            if proc.returncode:
                raise GateError(f"gate exited rc={proc.returncode}{_diagnosis(stderr)}")
            value = json.loads(stdout.decode("utf-8"))
            allowed = _ANSWER_KEYS | ({"checks", "source"} if mode == "checks" else set())
            if breach := _protocol_breach(value, allowed):
                raise GateError("invalid gate protocol (expected version 1 run/skip and "
                                f"bounded reason){breach}")
            return value
    except TimeoutError:
        raise deadline_error(cfg.run_gate.timeout_s) from None
    finally:
        if child is None and spawn is not None:
            child = await spawn
        if child is not None:
            transport, protocol = child
            with contextlib.suppress(ProcessLookupError):
                os.killpg(transport.get_pid(), signal.SIGKILL)
            await protocol.exited     # the process — not its pipes (_GateProtocol)
            transport.close()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        # Bounded diagnostics are kept in the run, not mixed into the protocol or the log.
        if mode != "inbox" and stderr:
            with contextlib.suppress(OSError), \
                    (run.run_dir / "gate-stderr.txt").open("a", encoding="utf-8") as fh:
                fh.write(f"--- {mode}\n" + stderr.decode("utf-8", "replace"))
        run.proc = None
