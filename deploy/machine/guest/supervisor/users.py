"""Who is logged in, and what each user holds: its home, its folders, its processes, its screen.

A user's end has one order that must hold: every process first, then the folders, then the home.
Nothing starts as a user whose end has begun.
"""
from __future__ import annotations

import itertools
import threading
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .cgroups import Group
from .system import Program, Space, System
from .wire import Message, RefusedError

if TYPE_CHECKING:
    from .screens import Screen

#: From being asked to end until being killed, and from there until giving up.
TERM_GRACE_S = 5.0
KILL_WAIT_S = 10.0


def tops(paths: Iterable[str]) -> set[str]:
    """The paths that lie in no other of `paths`. One mount shows a folder with all that is
    staged below it, so only these are mounted.
    """
    found: set[str] = set()
    for path in sorted(paths, key=len):
        if not any(covers(top, path) for top in found):
            found.add(path)
    return found


def covers(folder: str, path: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def end_all(group: Group) -> None:
    """End every process of `group`: asked first, then killed. Returns when none is left."""
    group.terminate()
    if group.wait_empty(TERM_GRACE_S):
        return
    group.kill()
    if not group.wait_empty(KILL_WAIT_S):
        raise RefusedError(f"processes {group.pids()} did not end when they were killed")


class Turns:
    """The changes of one user's folders and screen, one at a time. As a context it waits for its
    turn, which is for the broker's requests. What a program of the user asks for has its turn at
    once or not at all: the broker gives the machine up, with everybody in it, when it waits long.
    """

    def __init__(self) -> None:
        self._turn = threading.RLock()
        self._counting = threading.Lock()
        #: How many of the broker's changes are being made or wait.
        self.asked = 0

    def __enter__(self) -> None:
        with self._counting:
            self.asked += 1
        self._turn.acquire()

    def __exit__(self, *_exc: object) -> None:
        self._turn.release()
        with self._counting:
            self.asked -= 1

    @contextmanager
    def at_once(self) -> Iterator[None]:
        if self.asked or not self._turn.acquire(blocking=False):
            raise RefusedError("the folders or the screen are being changed; try again")
        try:
            yield
        finally:
            self._turn.release()


@dataclass
class Tree:
    """The run's folders as one device, and the mounts made from it."""

    tag: str
    paths: set[str]
    mounts: dict[str, int]


class User:
    """One logged-in user."""

    def __init__(self, uid: int, name: str, home: str, disk: str, addresses: Message,
                 system: System) -> None:
        self.uid, self.name, self.home, self.disk = uid, name, home, disk
        self.system = system
        #: Held while the user's folders or its screen change.
        self.changing = Turns()
        self.tree: Tree | None = None
        self.screen: Screen | None = None
        self._starting = threading.Lock()
        self._ending = False
        self._numbers = itertools.count(1)
        system.add_account(uid, name, home)
        try:
            system.add_networks(uid, addresses)
            self.group = system.group(uid)
            self.space: Space = system.commands_space(uid, home, disk)
        except BaseException:
            system.remove_account(uid)
            raise

    # -- programs ----------------------------------------------------------------------------
    def start(self, job: Mapping[str, Any], *, space: Space | None = None,
              kind: str = "command") -> tuple[Program, Group]:
        """Start a program as this user, in a group of its own; refused once its end has begun."""
        with self._starting:
            if self._ending:
                raise RefusedError(f"user {self.uid} is being logged off")
            group = self.group.child(f"{kind}-{next(self._numbers)}")
            try:
                program = self.system.start(group, space or self.space, {"uid": self.uid, **job},
                                            on_screen=space is not None)
            except BaseException:
                group.remove()
                raise
            return program, group

    def end(self) -> None:
        """End every process of the user, its screen included, and start no other. One that is being
        started now is ended first: it may be slow to begin, and `_starting` is held until it does.
        """
        self._ending = True
        end_all(self.group)
        with self._starting:
            pass
        end_all(self.group)
        with self.changing:
            if self.screen is not None:
                self.screen.close()

    # -- folders -----------------------------------------------------------------------------
    def _check(self, paths: Iterable[str]) -> None:
        for path in paths:
            if covers(path, self.home):
                raise RefusedError(f"{path} holds the user's home and cannot be mounted over it")

    def mount_tree(self, tag: str, paths: list[str]) -> None:
        with self.changing:
            if self.tree is not None:
                raise RefusedError(f"user {self.uid} has its folders already")
            self._check(paths)
            made = self.space.do("mount_tree", uid=self.uid, home=self.home, tag=tag,
                                 paths=sorted(tops(paths)))
            self.tree = Tree(tag, set(paths), dict(made["mounts"]))

    def update_tree(self, paths: list[str]) -> None:
        """Make `paths` the user's folders. What is gone leaves at once, also from programs that
        still use it.
        """
        with self.changing:
            tree = self._tree()
            self._check(paths)
            wanted, gone = tops(paths), tree.paths - set(paths)
            if self.screen is not None:
                self.screen.keep_only(paths)
            dropped = [i for path, i in tree.mounts.items() if path not in wanted]
            if gone or dropped:
                self.space.do("take_away", ids=dropped, paths=sorted(gone))
                tree.paths -= gone
                tree.mounts = {path: i for path, i in tree.mounts.items() if path in wanted}
            if new := wanted - set(tree.mounts):
                made = self.space.do("bind_tree", uid=self.uid, home=self.home, paths=sorted(new))
                tree.mounts |= made["mounts"]
            tree.paths = set(paths)

    def unmount_tree(self) -> None:
        with self.changing:
            if self.tree is None:
                return
            if self.screen is not None:
                raise RefusedError(f"the screen of user {self.uid} still holds its folders")
            self.space.do("unmount_tree")
            self.tree = None

    def _tree(self) -> Tree:
        if self.tree is None:
            raise RefusedError(f"user {self.uid} has no folders")
        return self.tree

    # -- the end -----------------------------------------------------------------------------
    def close(self) -> None:
        """Unmount the home and remove the account. The user's processes and folders are gone."""
        with self.changing:
            if self.tree is not None:
                raise RefusedError(f"the folders of user {self.uid} are still mounted")
            if self.screen is not None or not self.group.wait_empty(0):
                raise RefusedError(f"user {self.uid} still has processes")
            self.end()
            self.space.do("close", home=self.home)
            self.space.release()
            self.system.remove_account(self.uid)


class Users:
    """Every logged-in user by its uid."""

    def __init__(self, system: System) -> None:
        self.system = system
        self._users: dict[int, User | None] = {}
        self._lock = threading.Lock()

    def login(self, uid: int, name: str, home: str, disk: str, addresses: Message) -> None:
        with self._lock:
            if uid in self._users:
                raise RefusedError(f"user {uid} is logged in already")
            self._users[uid] = None                 # taken, while its disk is awaited
        user = None
        try:
            user = User(uid, name, home, disk, addresses, self.system)
        finally:
            with self._lock:
                if user is None:
                    del self._users[uid]
                else:
                    self._users[uid] = user

    def get(self, uid: int) -> User:
        with self._lock:
            user = self._users.get(uid)
        if user is None:
            raise RefusedError(f"user {uid} is not logged in")
        return user

    def logoff(self, uid: int) -> None:
        self.get(uid).close()
        with self._lock:
            del self._users[uid]
