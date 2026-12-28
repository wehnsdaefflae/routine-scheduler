"""Run the supervisor: `python -m machine.guest.supervisor`, as root, by its systemd unit."""
from __future__ import annotations

import sys
import threading

from . import server
from .system import DOOR, System
from .users import Users


def main() -> int:
    system = System()
    users = Users(system)
    # The namespace of every user's commands holds this door; whose screen it is about is the
    # peer's uid.
    door = server.listen_unix(DOOR, 0o666)
    threading.Thread(target=server.serve, args=(door, server.answer_screen(users)),
                     daemon=True).start()
    broker = server.listen_vsock()
    sys.stderr.write(f"serving the broker on vsock port {server.VSOCK_PORT}\n")
    server.serve(broker, server.answer_broker(users), admits=server.from_host)
    return 1


if __name__ == "__main__":
    sys.exit(main())
