"""The two processes of the machine's container: `python3 -m machine.broker helper` as root and
`python3 -m machine.broker serve` as the operator's user. Neither starts unconfined.
"""

from __future__ import annotations

import logging
import os
import pwd
import queue
import signal
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import confinement, helper
from .blocked import Blocked
from .config import ConfigError, Environment, Settings, read_settings
from .engineenv import EngineEnv
from .guest import Guest
from .hypervisor import Hypervisor
from .lifecycle import Machine, container_ceiling_mb
from .network import Network
from .screens import Screens
from .server import Broker, Server, ensure_key
from .sessions import Sessions
from .snapshot import Snapshot
from .users import Users
from .wire import RefusalError

log = logging.getLogger("machine.broker")

EX_USAGE = 64
EX_CONFIG = 78
TICK_S = 2
#: The account the image was built with.
ACCOUNT = Path("/etc/rsched-user")


def build(env: Environment) -> Broker:
    """The broker's parts, put together."""
    def settings() -> Settings:
        return read_settings(env.control / "settings.json")

    root_helper = helper.Helper(env.runtime)
    hypervisor = Hypervisor(env)
    guest = Guest(hypervisor.vsock)
    # This process IS the machine container's broker, so its own cgroup is the machine's
    # ceiling; nowhere else is that true.
    machine = Machine(hypervisor, guest, Snapshot(env), settings,
                      ceiling_mb=container_ceiling_mb)
    screens = Screens(env.state / "run" / "screens", guest, lambda: settings().max_screens,
                      time.time)
    sessions = Sessions(env, machine, hypervisor, guest, root_helper, Users(env, time.time),
                        screens, Blocked(root_helper.blocked, time.time))
    return Broker(machine, sessions, screens, Network(settings, root_helper, time.time),
                  EngineEnv(env.checkout, env.engine_env), time.time)


def clear_sockets(env: Environment) -> None:
    """Remove what a broker that was killed left listening; nothing of it is alive."""
    screens = env.state / "run" / "screens"
    screens.mkdir(parents=True, mode=0o700, exist_ok=True)
    for stale in (*screens.iterdir(), *(env.state / "run").glob("*.sock")):
        stale.unlink()


def tick(broker: Broker) -> None:
    """The broker's own work, every few seconds. An error in one part does not stop the other."""
    try:
        broker.network.refresh()
    except RefusalError:
        pass                    # shown in the state, and said to the next caller
    except Exception:
        log.exception("the network rule")
    try:
        broker.machine.tick()
    except Exception:
        log.exception("the machine's timer")


def stop_asked() -> Callable[[float], bool]:
    """Listen for the container's stop from now on. The result waits up to so many seconds and says
    whether it came.
    """
    # A handler can interrupt itself, and two signals of one stop do come close together. A
    # `threading.Event` would then wait for a lock its own thread holds; this queue is made for it.
    came: queue.SimpleQueue[None] = queue.SimpleQueue()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: came.put(None))

    def wait(seconds: float) -> bool:
        try:
            came.get(timeout=seconds)
        except queue.Empty:
            return False
        return True

    return wait


def serve(env: Environment) -> int:
    """Answer callers until the container stops."""
    os.umask(0o077)
    env.state.mkdir(parents=True, exist_ok=True)
    clear_sockets(env)
    key = ensure_key(env.control / "key")
    broker = build(env)
    server = Server(env.control / "broker.sock", key, broker)
    stopped = stop_asked()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("listening; the machine is %s", broker.machine.state)
    while not stopped(TICK_S):
        tick(broker)
    log.info("the container stops")
    broker.machine.close()
    server.shutdown()
    return 0


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="[machine] %(message)s")
    if argv not in (["serve"], ["helper"]):
        log.error("usage: python3 -m machine.broker serve|helper")
        return EX_USAGE
    try:
        confinement.require()
        account = pwd.getpwnam(ACCOUNT.read_text(encoding="utf-8").strip())
        # Not the environment's HOME: root's own would leave the helper guarding no routine's root.
        env = Environment.read({**os.environ, "HOME": account.pw_dir})
        if argv == ["serve"]:
            return serve(env)
        helper.serve(env, account.pw_name, account.pw_uid)
    except (confinement.ConfinementError, ConfigError, RefusalError, KeyError,
            OSError) as exc:
        log.error("FATAL: %s", exc)
        return EX_CONFIG
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
