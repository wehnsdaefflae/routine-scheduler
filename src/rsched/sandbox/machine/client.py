"""The callers' side of the machine's protocol (`deploy/machine/PROTOCOL.md`), in two roles.

IMPORTED by the engine and the daemon for their own requests (`Connection`, `ask`). EXECUTED as
the command that stands in for one in the machine — `python client.py REQUEST… -- CMD ARGS…`: it
sends CMD with its own environment and working directory to the broker and relays output, exit
status and SIGTERM, so whoever runs it cannot tell it from CMD. It never runs CMD itself: what the
machine does not take is refused in the words `landlock.refusal` reads, and a command whose end
nobody saw exits `EXIT_EFFECTS_UNKNOWN`. Started by path, it imports nothing from this project.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import resource
import signal
import socket
import sys
from collections.abc import Callable
from pathlib import Path

PROTOCOL = 1
#: Names the directory shared with the broker; its default lies under the home.
CONTROL_VAR = "MACHINE_CONTROL"
_CONTROL = ".local/share/rsched-vm/machine"
#: The longest line either side may send.
LINE_MAX = 8 * 1024 * 1024
#: How long the broker gets to take a connection. Its answer may take as long as a boot.
_CONNECT_S = 5.0

EXIT_NOT_RUN = 97            # `landlock.EXIT_SANDBOX_FAILED`: with `_REFUSED`, nothing was run
EXIT_EFFECTS_UNKNOWN = 98    # the command was given to the machine and its end was not seen
_BLOCKED_NAMED = 10          # targets the line about blocked traffic names before it counts
_REFUSED = "sandbox: "       # `landlock.REFUSED`
_NO_MESSAGE = "the virtual machine's broker sent something that is no message"


class MachineError(Exception):
    """A request the machine did not do. `code` is the protocol's, or "silent" when no broker
    answered; `effects` is "unknown" when a command may have done part of its work.
    """

    def __init__(self, code: str, message: str, effects: str = "none") -> None:
        super().__init__(message)
        self.code = code
        self.effects = effects


def control_dir() -> Path:
    """The directory the broker's socket, its key and the machine's settings are in."""
    return Path(os.environ.get(CONTROL_VAR) or Path.home() / _CONTROL)


class Connection:
    """One request to the broker, open until `close`. OSError never leaves it: a broker that is not
    there is a `MachineError` like any other.
    """

    def __init__(self, control: Path, request: dict, *, timeout: float | None = None) -> None:
        try:
            key = (control / "key").read_text(encoding="ascii").strip()
        except (OSError, ValueError) as exc:
            raise MachineError("silent", f"the virtual machine is not set up here: its key cannot "
                                         f"be read ({exc})") from None
        line = json.dumps({**request, "protocol": PROTOCOL}, separators=(",", ":")).encode() + b"\n"
        if len(line) > LINE_MAX:
            raise MachineError("refused", "the command, its environment and its folders are longer "
                                          "than one request to the virtual machine may be")
        self._unread = bytearray()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.sock.settimeout(_CONNECT_S)
            self.sock.connect(str(control / "broker.sock"))
            self.sock.settimeout(timeout)
            self.sock.sendall(f"{key}\n".encode() + line)
        except OSError as exc:
            self.sock.close()
            raise MachineError("silent", "the virtual machine's broker does not answer "
                                         f"({control / 'broker.sock'}: {exc})") from None

    def next(self) -> dict | None:
        """The next message, or None at the end of the connection. A refusal is raised;
        TimeoutError leaves what has arrived in place, so a caller may simply ask again.
        """
        while (end := self._unread.find(b"\n")) < 0:
            if len(self._unread) > LINE_MAX:
                raise MachineError("lost", _NO_MESSAGE, "unknown")
            try:
                data = self.sock.recv(65536)
            except TimeoutError:
                raise
            except OSError:
                return None
            if not data:
                return None
            self._unread += data
        line = bytes(self._unread[:end])
        del self._unread[:end + 1]
        try:
            message = json.loads(line)
        except ValueError:
            message = None
        if not isinstance(message, dict):
            raise MachineError("lost", _NO_MESSAGE, "unknown")
        if isinstance(error := message.get("error"), dict):
            raise MachineError(str(error.get("code")), str(error.get("message")),
                               str(error.get("effects") or "unknown"))
        return message

    def send(self, message: dict) -> None:
        """Say one more thing; a broker that is gone is met at the next read."""
        with contextlib.suppress(OSError):
            self.sock.sendall(json.dumps(message, separators=(",", ":")).encode() + b"\n")

    def close(self) -> None:
        """Give back what the request held."""
        self.sock.close()


def ask(control: Path, op: str, *, timeout: float, **fields: object) -> dict:
    """The answer to one of the operator's requests, within `timeout` seconds of silence."""
    connection = Connection(control, {"op": op, **fields}, timeout=timeout)
    try:
        answer = connection.next()
    except TimeoutError:
        answer = None
    finally:
        connection.close()
    if answer is None:
        raise MachineError("silent", "the virtual machine's broker does not answer")
    return answer


# ---- the command that stands in for one in the machine -------------------------------------


class _Stop:
    """The caller's SIGTERM, passed on once the request is out and never before: a signal handler
    may run in the middle of sending it.
    """

    def __init__(self) -> None:
        self._asked = False
        self._passed = False
        self._connection: Connection | None = None
        signal.signal(signal.SIGTERM, self._signalled)

    def _signalled(self, _signum: int, _frame: object) -> None:
        self._asked = True
        self._pass_on()

    def _pass_on(self) -> None:
        if self._asked and not self._passed and self._connection is not None:
            self._passed = True
            self._connection.send({"signal": "TERM"})

    def sent(self, connection: Connection) -> None:
        """The request is out."""
        self._connection = connection
        self._pass_on()


def _write(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def _end_as(code: int | None, signum: int | None) -> int:
    """This command's exit status, or its death by the signal that ended it."""
    if signum is None:
        return EXIT_EFFECTS_UNKNOWN if code is None else code
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with contextlib.suppress(OSError, ValueError):      # SIGKILL and SIGSTOP take no handler
        signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)
    return 128 + signum


def _blocked(targets: list[str]) -> str:
    """The line about what the operator's network rule kept from the command."""
    rest = len(targets) - _BLOCKED_NAMED
    return ("\n[machine] The network rule of the virtual machine blocked: "
            f"{', '.join(targets[:_BLOCKED_NAMED])}{f' and {rest} more' if rest > 0 else ''}. "
            "Only the operator can change that rule.\n")


def _relay(connection: Connection) -> int:
    """Carry the command's frames to this process's own streams; its exit status."""
    while (frame := connection.next()) is not None:
        if "stdout" in frame:
            _write(1, base64.b64decode(frame["stdout"]))
        elif "stderr" in frame:
            _write(2, base64.b64decode(frame["stderr"]))
        elif "blocked" in frame:
            _write(2, _blocked(frame["blocked"]).encode())
        elif "exit" in frame:
            return _end_as(frame["exit"].get("code"), frame["exit"].get("signal"))
    raise MachineError("lost", "the connection to the virtual machine ended. The command had been "
                               "given to the machine, so what it did is unknown; do not simply run "
                               "it again", "unknown")


def _refusal(exc: MachineError) -> tuple[int, str]:
    if exc.effects == "none":
        return EXIT_NOT_RUN, f"{_REFUSED}{str(exc).rstrip('.')}. The command was not run.\n"
    return EXIT_EFFECTS_UNKNOWN, f"[machine] {exc}\n"


def _guarded(work: Callable[[], int]) -> int:
    try:
        return work()
    except MachineError as exc:
        code, said = _refusal(exc)
        _write(2, said.encode())
        return code


def _environment(unset: frozenset[str]) -> dict[str, str]:
    """This process's environment without the variables the request names: those whose value is
    a path of the host's that the machine does not have.
    """
    return {name: value for name, value in os.environ.items() if name not in unset}


def main(argv: list[str]) -> int:
    """`REQUEST… -- CMD ARGS…`, the request's JSON in as many arguments as its length needs. It
    names the broker's directory as `control` and the variables the command is not to inherit as
    `unset`; the rest is the protocol's `call`.
    """
    at = argv.index("--")
    request = json.loads("".join(argv[:at]))
    control = Path(request.pop("control"))
    unset = frozenset(request.pop("unset", ()))
    stop = _Stop()

    def work() -> int:
        connection = Connection(control, {"op": "call", "argv": argv[at + 1:],
                                          "cwd": str(Path.cwd()), "env": _environment(unset),
                                          **request})
        stop.sent(connection)
        return _relay(connection)

    return _guarded(work)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
