"""A routine whose commands run in the virtual machine: the broker of `machine_builders` answering
on the socket the engine's client looks for, and real run contexts over its homes. A command that
reached the machine is in `vm.ran()`; one that ran anywhere else is not."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path

from ctx_builders import make_ctx
from helpers import util_library
from machine_builders import World, machine_world
from rsched.config import ServerConfig
from rsched.engine.loop.run_context import RunContext
from rsched.permissions.grantpolicy import GrantPolicy

#: A program that says it ran, and where the test can see it.
MARK = "import pathlib\npathlib.Path({path!r}).write_text('ran')\nprint('hello')\n"


class Vm:
    """The broker's world, seen from the engine."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.home = world.home
        self.server = ServerConfig(
            routines_home=self.home / "routines", conversations_home=self.home / "conversations",
            background_home=self.home / "background", libraries_home=self.home / "libraries",
            sandbox="off")
        self.server.libraries_home.mkdir(exist_ok=True)

    def ctx(self, slug: str = "alpha", *, isolation: str = "vm", **routine: object) -> RunContext:
        """A run of the routine `slug`, without a lease of its own."""
        return make_ctx(self.server.routines_home, slug=slug, server=self.server,
                        grants=GrantPolicy(), routine_overrides={"isolation": isolation, **routine})

    def ran(self) -> list[dict]:
        """The commands the machine's guest was given."""
        return [asked for asked in self.world.supervisor.asked if asked["op"] == "run"]

    def gone(self) -> None:
        """The broker is not there any more."""
        (self.world.env.control / "broker.sock").unlink()

    def util(self, name: str, *, calls: str = "(none)", body: str = "print('hello')") -> Path:
        """A library util that has no dependencies."""
        return util_library(self.server.libraries_home, name, util_text(name, calls, body))


def util_text(name: str, calls: str, body: str) -> str:
    """The source of a util with `calls:` and nothing else declared."""
    return (f'# /// script\n# dependencies = []\n# ///\n"""{name} — a test util.\n\n'
            f'usage: gu {name}\ntags: a, b, c\nsecrets: (none)\nnet: no\nfs: roots\n'
            f'calls: {calls}\n"""\n{body}\n')


@contextlib.contextmanager
def machine_runs(monkeypatch) -> Iterator[Vm]:
    """A `Vm` whose broker answers where the engine looks for it."""
    with machine_world(monkeypatch) as world:
        (world.env.control / "broker.sock").symlink_to(world.env.control / "b.sock")
        monkeypatch.setenv("MACHINE_CONTROL", str(world.env.control))
        yield Vm(world)
