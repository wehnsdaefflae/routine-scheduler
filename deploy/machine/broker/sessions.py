"""Who is logged in: a user is logged in with its first lease and logged off with its last.

A log-in attaches the home disk, stages the user's folders and plugs their file daemon in; a
log-off takes all of it out again in the one order after which the machine may be suspended. One
user's changes happen one at a time (`_holding`); different users' beside each other.
"""

from __future__ import annotations

import contextlib
import logging
import os
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from . import links, tree
from .blocked import Blocked
from .config import Environment
from .filedaemon import FileDaemon
from .guest import Guest, GuestLostError, GuestRefusedError
from .helper import Helper
from .hypervisor import Hypervisor, HypervisorError
from .leases import Lease
from .lifecycle import Machine
from .screens import Screens
from .tree import Entry
from .users import User, Users
from .wire import RefusalError

log = logging.getLogger("machine.broker")

#: How long the commands of an ended run get to be gone before their connections are cut.
CALLS_END_S = 20


@dataclass(eq=False)
class Session:
    """One logged-in user and how far its log-in has come, which is what a log-off undoes."""

    user: User
    uid: int
    epoch: int
    #: Its place on both network links.
    place: int
    leases: dict[str, Lease] = field(default_factory=dict)
    staged: dict[str, Entry] = field(default_factory=dict)
    #: The paths the guest was last told to show; None before it was told any.
    shown: list[str] | None = None
    disk: bool = False
    account: bool = False
    device: bool = False
    daemon: FileDaemon | None = None

    @property
    def disk_name(self) -> str:
        return f"home-{self.uid}"

    @property
    def tag(self) -> str:
        return f"tree-{self.uid}"


class Sessions:
    """The logged-in users of the running machine."""

    def __init__(self, env: Environment, machine: Machine, hypervisor: Hypervisor, guest: Guest,
                 helper: Helper, users: Users, screens: Screens, blocked: Blocked,
                 daemon: Callable[[Path, Path, Path, int], FileDaemon] = FileDaemon) -> None:
        self._env = env
        self._machine = machine
        self._hypervisor = hypervisor
        self.guest = guest
        self._helper = helper
        self._users = users
        self._screens = screens
        self.blocked = blocked
        self._daemon = daemon
        self._last_place = links.PLACES[-1]
        self._changed = threading.Condition()
        self._held: set[str] = set()
        self._open: dict[str, Session] = {}
        #: Users whose log-off failed, with the reason: their home may still be mounted.
        self._stuck: dict[str, str] = {}
        machine.tenants = self

    @contextlib.contextmanager
    def _holding(self, name: str, *, after_runs: bool = False) -> Iterator[None]:
        """This user is one thread's alone; `after_runs`, only once its ended runs are cleared:
        until then their commands may still be there.
        """
        with self._changed:
            self._changed.wait_for(lambda: name not in self._held and not (
                after_runs and any(run.over.is_set() for run in self._runs(name))))
            self._held.add(name)
        try:
            yield
        finally:
            with self._changed:
                self._held.discard(name)
                self._changed.notify_all()

    def _runs(self, name: str) -> list[Lease]:
        """The user's run leases, those that are over and not yet cleared among them."""
        session = self._open.get(name)
        return [r for r in list(session.leases.values()) if r.kind == "run"] if session else []

    # -- a lease comes and goes --------------------------------------------------------------

    def enter(self, lease: Lease) -> Session:
        """Log the lease's user in, or join its session, with the lease's folders in view.
        RefusalError when that cannot be done, after which the lease holds nothing.
        """
        name = str(lease.user)
        for old in self._runs(name):
            if lease.kind == "run" and old.run_id == lease.run_id:
                old.end("superseded", "the same run came back with a new lease")
        with self._holding(name, after_runs=lease.parent is None), self._telling_loss(lease):
            lease.refuse_if_over()
            if lease.epoch != self._machine.epoch or self._machine.state != "running":
                raise RefusalError("lost", "the machine was lost")
            if lease.parent is not None and lease.parent.over.is_set():
                raise RefusalError("refused", "the run this command belongs to is over")
            if why := self._stuck.get(name):
                raise RefusalError("busy", f"{name} could not be logged off ({why}); it can log in "
                                           "again after the machine's next clean boot, which "
                                           "comes as soon as nobody needs it")
            session = self._open.get(name)
            if session is not None:
                session.leases[lease.id] = lease
                try:
                    self._show(session)
                except BaseException:
                    self._drop_lease(session, lease)
                    raise
                return session
            uid = self._users.uid(lease.user)
            with self._changed:
                session = Session(lease.user, uid, lease.epoch, self._free_place(),
                                  {lease.id: lease})
                self._open[name] = session
            try:
                self._log_in(session)
            except BaseException:
                self._log_off(session)
                raise
            return session

    def _free_place(self) -> int:
        """A place on the links nobody holds, the one that was free for longest."""
        held = {session.place for session in self._open.values()}
        first = self._last_place - links.PLACES[0] + 1
        for place in (*links.PLACES[first:], *links.PLACES[:first]):
            if place not in held:
                self._last_place = place
                return place
        raise RefusalError("busy", f"{len(held)} users are logged in, and the machine's network "
                                   "has no address for another")

    @contextlib.contextmanager
    def _telling_loss(self, lease: Lease) -> Iterator[None]:
        """A guest that stopped answering is the machine's loss, and the caller's refusal."""
        try:
            yield
        except GuestLostError as exc:
            self._machine.lost(lease.epoch, str(exc))
            raise RefusalError("lost", f"the machine was lost: {exc}") from None
        except (GuestRefusedError, HypervisorError) as exc:
            raise RefusalError("refused", f"{lease.user} could not be logged in: {exc}") from None

    def leave(self, lease: Lease) -> None:
        """The lease is over: log its user off when it was the last, else take its folders away."""
        name = str(lease.user)
        self._screens.done(name, lease)
        if lease.kind == "run":
            self._end_calls(lease)
        with self._holding(name):
            session = self._open.get(name)
            if session is not None and lease.id in session.leases:
                self._drop_lease(session, lease)

    def _drop_lease(self, session: Session, lease: Lease) -> None:
        del session.leases[lease.id]
        if not session.leases:
            self._log_off(session)
            return
        try:
            self._show(session)
        except GuestLostError as exc:
            self._machine.lost(session.epoch, str(exc))
        except (GuestRefusedError, HypervisorError, RefusalError) as exc:
            self._machine.taint(f"folders of {session.user} could not be taken away: {exc}")

    def _end_calls(self, run: Lease) -> None:
        """End every command of a run that is over, and return when they are gone. The run stays in
        its session until then, so a resumed one never meets its predecessor's commands.
        """
        name = str(run.user)

        def calls() -> list[Lease]:
            session = self._open.get(name)
            return [c for c in list(session.leases.values()) if c.parent is run] if session else []

        def gone() -> bool:
            left = calls()
            for call in left:       # each time: one may have been on its way in
                call.end("run_over", "the run this command belongs to is over")
            return not left

        with self._changed:
            if not self._changed.wait_for(gone, CALLS_END_S):
                for call in calls():
                    call.cut()
                self._changed.wait_for(gone, CALLS_END_S)

    # -- the steps ---------------------------------------------------------------------------

    def _log_in(self, session: Session) -> None:
        uid = session.uid
        disk = self._users.home_disk(session.user, uid)
        self._hypervisor.attach_disk(session.disk_name, disk)
        session.disk = True
        own = links.COMMANDS.address(session.place)
        self.blocked.holds(own, str(session.user))
        self.guest.ask("login", uid=uid, user=str(session.user), home=str(self._env.home),
                       disk=session.disk_name, commands=own,
                       screens=links.SCREENS.address(session.place))
        session.account = True
        self._stage(session, self._wanted(session))
        sock = self._env.state / "run" / f"{session.tag}.sock"
        log_file = self._env.state / "vm" / f"{session.tag}.log"
        session.daemon = self._daemon(self._helper.stage_dir(uid), sock, log_file, uid)
        self._hypervisor.attach_folder(session.tag, sock)
        session.device = True
        paths = tree.tops(session.staged)
        self.guest.ask("mount_tree", uid=uid, tag=session.tag, paths=paths)
        session.shown = paths
        log.info("%s is logged in as uid %d", session.user, uid)

    def _wanted(self, session: Session) -> dict[str, Entry]:
        own = [Entry(str(path), "ro") for path in self._env.system_shares]
        return tree.union([own, *(lease.tree for lease in session.leases.values())])

    def _show(self, session: Session) -> None:
        """Bring the user's folders to what its leases ask for now. What leaves is taken from the
        guest before the host, what comes is there before the guest is told.
        """
        wanted = self._wanted(session)
        gone, _new = tree.changes(session.staged, wanted, self._stale(session))
        keep = [path for path in session.shown or () if path not in gone]
        if keep != session.shown:
            self.guest.ask("update_tree", uid=session.uid, paths=keep)
            session.shown = keep
        self._stage(session, wanted)
        paths = tree.tops(session.staged)
        if paths != session.shown:
            self.guest.ask("update_tree", uid=session.uid, paths=paths)
            session.shown = paths

    def _stale(self, session: Session) -> set[str]:
        """The staged paths whose name leads to another file by now: a file written anew and renamed
        into place keeps its name, and the stage would go on showing the old one. A `list` is stale
        when the host's own directory shows: what hid the rest of it is gone.
        """
        stage = self._helper.stage_dir(session.uid)
        stale = set()
        for path, entry in session.staged.items():
            listed = entry.mode == "list"
            try:
                same = os.path.samestat(os.lstat(path), os.lstat(stage / path[1:]))
            except OSError:
                same = False
            if same == listed:
                stale.add(path)
        return stale

    def _stage(self, session: Session, wanted: dict[str, Entry]) -> None:
        stale = self._stale(session) if session.staged else ()
        gone, new = tree.changes(session.staged, wanted, stale)
        if gone:
            self._helper.unbind(session.uid, gone)
            for path in gone:
                del session.staged[path]
        if new or session.shown is None:
            skipped = set(self._helper.bind(session.uid, new))
            session.staged |= {e.path: e for e in new if e.path not in skipped}

    def _log_off(self, session: Session) -> bool:
        """Undo the log-in as far as it came; False when the guest is gone. Never raises: that is
        the machine's loss, and a step that fails leaves the user locked out until a clean boot.
        """
        name, uid = str(session.user), session.uid
        self._screens.forget(name)
        try:
            if session.account:
                self.guest.ask("end_user", uid=uid)
            if session.shown is not None:
                self.guest.ask("unmount_tree", uid=uid)
            if session.device:
                self._hypervisor.detach(session.tag)
                session.device = False
            self._unserve(session)
            if session.account:
                self.guest.ask("logoff", uid=uid)
            if session.disk:
                self._hypervisor.detach(session.disk_name)
            log.info("%s is logged off", name)
            self._open.pop(name, None)
        except GuestLostError as exc:
            self._machine.taint(f"the guest was lost while {name} was logged off: {exc}")
            self._stuck[name] = str(exc)
            self._machine.lost(session.epoch, str(exc))
            return False
        except (GuestRefusedError, HypervisorError, RefusalError) as exc:
            # the file daemon stays: a folder that is still mounted hangs its readers without it
            self._stuck[name] = str(exc)
            self._machine.taint(f"{name} could not be logged off: {exc}")
        return True

    def _unserve(self, session: Session) -> None:
        """Take away what served the user's folders on the host."""
        if session.daemon is not None:
            session.daemon.stop()
            session.daemon = None
        if session.account:
            self._helper.unstage(session.uid)
            session.staged.clear()

    # -- what the machine asks before it goes --------------------------------------------------

    def log_off_all(self) -> None:
        """Log everybody off, whoever still holds a lease. A guest that is gone is asked for nobody
        else: the silence of each request would outlast the container's stop grace.
        """
        for name in list(self._open):
            with self._holding(name):
                if (session := self._open.get(name)) and name not in self._stuck:
                    session.leases.clear()
                    if not self._log_off(session):
                        return

    def abandon(self) -> None:
        """The guest is gone: end what served its users on this host."""
        for name in list(self._open):
            with self._holding(name):
                if session := self._open.pop(name, None):
                    self._screens.forget(name)
                    try:
                        self._unserve(session)
                    except RefusalError as exc:
                        log.error("the folders of %s are still staged: %s", name, exc)
        self._stuck.clear()

    # -- views ---------------------------------------------------------------------------------

    def anybody(self) -> bool:
        """Whether any user is logged in."""
        return bool(self._open)

    def forget_user(self, user: User) -> bool:
        """Delete a user for good; `busy` while it is logged in."""
        with self._holding(str(user)):
            if str(user) in self._open:
                raise RefusalError("busy", f"{user} is logged in")
            return self._users.forget(user)

    def describe(self) -> list[dict]:
        """Every user the machine knows, logged in or not."""
        screens = self._screens.describe()
        rows = []
        for name, uid in sorted(self._users.known().items()):
            session = self._open.get(name)
            staged = list(session.staged.values()) if session else []
            rows.append({"user": name, "uid": uid, "logged_in": session is not None,
                         "folders": [{"path": e.path, "mode": e.mode} for e in staged],
                         "screen": screens.get(name)})
        return rows
