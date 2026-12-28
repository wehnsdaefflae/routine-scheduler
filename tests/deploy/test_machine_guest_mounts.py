"""The guest's mounts, made for real in a user namespace of this machine: what a user's commands
see, what its screen sees, and that a link a user planted leads no mount astray."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
NAMESPACES = ["unshare", "--user", "--map-root-user", "--mount"]


def _namespaces_work() -> bool:
    try:
        return subprocess.run([*NAMESPACES, "mount", "-t", "tmpfs", "none", "/mnt"],
                              capture_output=True, check=False, timeout=20).returncode == 0
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _namespaces_work(),
                                reason="this kernel gives no user namespace that may mount")

#: The two devices are stood in for: the home disk by one folder, the run's folders by a ramfs,
#: which is told from the rest by its type as virtio-fs is.
PRELUDE = """
import os, sys, json
from pathlib import Path
sys.path.insert(0, {deploy!r})
from machine.guest.supervisor import mounts, namespace

real = mounts.mount
real("none", "/", flags=mounts.PRIVATE | 0x4000)
# Not below /tmp, which the code under test covers.
base = Path("/mnt")
real("tmpfs", str(base), "tmpfs")
home, disk, stage = base / "home", base / "disk", base / "stage"
for made in (home, disk, stage, base / "runtime", base / "vnc"):
    made.mkdir()
(base / "door").touch()
(base / "resolver").write_text("nameserver 192.0.2.1\\n")
real("ramfs", str(stage), "ramfs")
real("tmpfs", str(disk), "tmpfs")

def stand_in(source, target, fstype="", flags=0, data=""):
    if fstype == "ext4":
        real(str(disk), target, flags=0x1000)
    elif fstype == "virtiofs":
        real(str(stage), target, flags=0x1000)
    else:
        real(source, target, fstype, flags, data)
mounts.mount = stand_in
namespace._virtiofs = lambda: [m for m in mounts.table()
                               if m.fstype == "ramfs" and m.path != str(stage)]

run = base / "home/routines/alpha"
def staged(path):
    return stage / str(path).lstrip("/")
def job(**more):
    return {{"uid": 0, "home": str(home), "disk": str(disk), "tag": "fs", **more}}
def commands():
    namespace.open_commands(job(runtime=str(base / "runtime"), door=str(base / "door")))
def screen():
    real("tmpfs", "/etc", "tmpfs")
    Path("/etc/resolv.conf").write_text("nameserver 198.51.100.1\\n")
    namespace.open_screen(job(runtime=str(base / "runtime"), vnc=str(base / "vnc"),
                              resolver=str(base / "resolver")))
def both():
    # A namespace for the commands, with the run's `state`, and one for the screen, which is
    # entered. The stand-in for the device is attached once, as the kernel wants it.
    host = os.open("/proc/self/ns/mnt", os.O_RDONLY)
    os.unshare(os.CLONE_NEWNS)
    commands()
    namespace.mount_tree(job(paths=[str(run / "state")]))
    spaces["commands"] = os.open("/proc/self/ns/mnt", os.O_RDONLY)
    os.setns(host, os.CLONE_NEWNS)
    os.unshare(os.CLONE_NEWNS)
    screen()
    spaces["screen"] = os.open("/proc/self/ns/mnt", os.O_RDONLY)
spaces = {{}}
def among_commands(call):
    os.setns(spaces["commands"], os.CLONE_NEWNS)
    try:
        return call()
    finally:
        os.setns(spaces["screen"], os.CLONE_NEWNS)
def show(path, target, rw):
    return among_commands(lambda: namespace.show(
        job(path=str(path), target=str(target), rw=rw, into=spaces["screen"])))
def gone(target, made):
    return {{"shown": [{{"target": str(target), "id": made["mount"]}}]}}
def refused(call, *words):
    try:
        call()
    except OSError as exc:
        assert all(w in str(exc) for w in words), exc
        return
    raise AssertionError("it was done")
staged(run / "state").mkdir(parents=True)
staged(run / "routine.yaml").write_text("sealed")
"""


def _inside(body: str) -> None:
    code = PRELUDE.format(deploy=str(DEPLOY)) + textwrap.dedent(body)
    done = subprocess.run([*NAMESPACES, sys.executable, "-c", code], capture_output=True,
                          text=True, check=False, timeout=60)
    assert done.returncode == 0, done.stderr


def test_a_command_finds_the_runs_folders_at_their_own_paths_and_the_rest_private():
    _inside("""
        Path("/tmp/of-the-guest").touch()
        commands()
        made = namespace.mount_tree(job(paths=[str(run)]))["mounts"]
        assert (run / "routine.yaml").read_text() == "sealed"
        assert set(made) == {str(run)}
        assert os.listdir("/tmp") == [] and os.stat("/tmp").st_mode & 0o7777 == 0o1777
        Path("/tmp/a").touch()
        assert Path("/var/tmp/a").exists() and (disk / ".machine/tmp/a").exists()
        assert sorted(os.listdir("/run")) == ["lock", "private", "screen-door.sock", "user"]
        assert os.stat("/run/private").st_mode & 0o777 == 0o700
        """)


def test_what_the_last_login_left_in_tmp_is_gone():
    _inside("""
        (disk / ".machine/tmp/deep").mkdir(parents=True)
        (disk / ".machine/tmp/deep/a").touch()
        commands()
        assert os.listdir("/tmp") == []
        """)


def test_the_screen_and_the_commands_find_no_way_into_each_others_tmp():
    """Both temporary folders lie on the one home disk, which both can walk; a folder that the user
    put there beforehand is closed like one that was made for it."""
    _inside("""
        (disk / ".machine").mkdir()
        (disk / ".machine").chmod(0o777)
        given = []
        os.chown = lambda path, uid, gid, **_: given.append((os.path.realpath(path), uid, gid))
        commands()
        assert os.stat(disk / ".machine").st_mode & 0o777 == 0o700
        assert (str(home / ".machine"), 0, 0) in given
        assert os.stat("/tmp").st_mode & 0o7777 == 0o1777
        """)


@pytest.mark.parametrize("planted", ["routines", ".machine", ".machine/tmp"])
def test_a_link_in_the_home_leads_no_mount_out_of_it(planted):
    """The home is the user's: what it puts in a mount point's place must not have root mount the
    run's folders, or an emptied folder, over the guest's own files."""
    _inside(f"""
        target = base / "guest-etc"
        (target / "alpha").mkdir(parents=True)
        (target / "passwd").write_text("root")
        link = disk / {planted!r}
        link.parent.mkdir(exist_ok=True)
        link.symlink_to(target)
        def both():
            commands()
            namespace.mount_tree(job(paths=[str(run)]))
        if {planted!r} == ".machine/tmp":
            both()
            assert not link.is_symlink()
        else:
            refused(both, "link")
        assert (target / "passwd").read_text() == "root"
        assert not [m for m in mounts.table() if m.path.startswith(str(target))]
        """)


def test_a_folder_that_is_gone_leaves_at_once_even_under_a_new_name():
    """The user can rename the folder above a mount point; the mount is found by its id."""
    _inside("""
        other = base / "home/background/beta"
        staged(other).mkdir(parents=True)
        commands()
        made = namespace.mount_tree(job(paths=[str(run), str(other)]))["mounts"]
        (home / "background").rename(home / "hidden")
        held = os.open(home / "hidden/beta", os.O_RDONLY)
        namespace.take_away({"ids": [made[str(other)]], "paths": [str(other)]})
        assert not [m for m in mounts.table() if m.path.endswith("/beta")]
        assert (run / "routine.yaml").exists()
        """)


def test_a_busy_folder_is_an_error_and_never_a_lazy_unmount():
    _inside("""
        commands()
        namespace.mount_tree(job(paths=[str(run)]))
        held = os.open(run / "routine.yaml", os.O_RDONLY)
        refused(lambda: namespace.unmount_tree({}), "busy")
        os.close(held)
        namespace.unmount_tree({})
        assert namespace._virtiofs() == []
        of_disk = next(m.device for m in mounts.table() if m.path == str(disk))
        namespace.close(job())
        assert [m.path for m in mounts.table() if m.device == of_disk] == []
        """)


def test_a_folder_that_leaves_two_places_in_one_step_does_not_stop_the_log_off():
    """The kernel mounts and unmounts an inner folder in the device and at its own place at once. A
    log-off that fails keeps the machine from ever being suspended."""
    _inside("""
        commands()
        namespace.mount_tree(job(paths=[str(run)]))
        real("ramfs", f"{namespace.TREE}{run}/state", "ramfs")
        assert os.path.ismount(run / "state")
        namespace.unmount_tree({})
        assert not namespace._virtiofs()
        """)


def test_when_one_folder_cannot_be_bound_none_stays():
    _inside("""
        commands()
        refused(lambda: namespace.mount_tree(job(paths=[str(run), "/srv/missing"])), "missing")
        assert namespace._virtiofs() == []
        """)


def test_the_screen_sees_the_home_and_only_what_was_shown_to_it():
    _inside("""
        (staged(run / "state") / "seen").touch()
        both()
        assert Path("/etc/resolv.conf").read_text() == "nameserver 192.0.2.1\\n"
        assert Path(namespace.VNC_DIR).is_dir()
        assert not Path(namespace.DOOR).exists(), "a program there could ask for any folder"
        assert Path("/tmp/.X11-unix").is_dir() and (disk / ".machine/screen-tmp").is_dir()
        assert not (run / "state/seen").exists(), "the home keeps the empty mount points"
        target = home / "mnt/state"
        made = show(run / "state", target, rw=False)
        assert not Path(namespace.TREE).exists(), "the device is attached for the commands alone"
        refused(lambda: (target / "a").touch(), "Read-only")
        namespace.hide(gone(target, made))
        assert not target.exists()
        show(run / "state", target, rw=True)
        (target / "a").touch()
        assert (staged(run / "state") / "a").exists()
        refused(lambda: show("/srv/other", home / "mnt/other", rw=False), "not among")
        """)


def test_what_is_mounted_for_the_commands_later_does_not_appear_in_a_shown_folder():
    """A folder inside a shown one is a mount of its own, which comes into being when the commands
    first use it. Passed on to the screen it would be writable there, in a folder for reading."""
    _inside("""
        both()
        target = home / "mnt/alpha"
        inner = staged(run / "state/inner")
        inner.mkdir()
        show(run, target, rw=False)
        def use():
            real("tmpfs", f"{namespace.TREE}{run}/state/inner", "tmpfs")
            Path(f"{namespace.TREE}{run}/state/inner/new").touch()
        among_commands(use)
        assert (target / "state/inner").is_dir() and not (target / "state/inner/new").exists()
        refused(lambda: (target / "state/inner/x").touch(), "Read-only")
        """)


#: Writes to the file it is given in the first moment in which it may.
_WAITS = """
import os, sys
print("ready", flush=True)
while True:
    try:
        os.write(os.open(sys.argv[1], os.O_WRONLY), b"x")
    except OSError:
        pass
"""


def test_a_folder_shown_for_reading_was_never_writable():
    """The screen's programs wait for it: a file one of them could open for writing in between would
    also keep the folder from becoming read-only at all."""
    _inside(f"""
        import subprocess
        waits = {_WAITS!r}
        both()
        target = home / "mnt/state"
        (staged(run / "state") / "notes").touch()
        program = subprocess.Popen([sys.executable, "-c", waits, str(target / "notes")],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            program.stdout.readline()
            for _ in range(200):
                made = show(run / "state", target, rw=False)
                namespace.hide(gone(target, made))
        finally:
            program.kill()
            program.wait()
        assert (staged(run / "state") / "notes").read_text() == ""
        """)


def test_taking_a_folder_away_unmounts_nothing_else():
    """The mount point lies in the user's home. A link put above it after the mounts were listed
    must not have root unmount what covers the guest's own /tmp or /run."""
    _inside("""
        both()
        target = home / "mnt/tmp"
        made = show(run / "state", target, rw=True)
        listed = namespace._virtiofs
        def swapped():
            rows = listed()
            if not (home / "aside").exists():
                (home / "mnt").rename(home / "aside")
                (home / "mnt").symlink_to("/")
            return rows
        namespace._virtiofs = swapped
        namespace.hide(gone(target, made))
        assert os.path.ismount("/tmp")
        assert not os.path.ismount(home / "aside/tmp")
        """)


def test_a_file_among_the_folders_is_mounted_as_a_file():
    _inside("""
        name = base / "home/.config/tool.conf"
        staged(name).parent.mkdir(parents=True)
        staged(name).write_text("x")
        commands()
        namespace.mount_tree(job(paths=[str(name)]))
        assert name.read_text() == "x"
        """)


def test_a_user_that_fills_its_runtime_folder_takes_no_room_from_the_guest():
    """Its sockets are seen from outside its namespace, so the folder lies in the guest's own /run,
    where the next user's log-in and the system need room too."""
    _inside("""
        import threading
        from machine.guest.supervisor import system
        system.USERS_DIR = base / "guest-run/users"
        system._run = lambda *_: None
        system.USERS_DIR.parent.mkdir()
        real("tmpfs", str(system.USERS_DIR.parent), "tmpfs", 0, "size=64m")
        guest = object.__new__(system.System)
        guest._accounts, guest._memory = threading.Lock(), threading.Lock()
        guest._root, guest._limits = system.cgroups.Group(base / "cgroup"), None
        guest.add_account(0, "routines/alpha", str(home))
        with open(system.USERS_DIR / "0/runtime/full", "wb", buffering=0) as full:
            refused(lambda: [full.write(bytes(2**20)) for _ in range(100)], "space")
        (system.USERS_DIR / "1").mkdir()
        (system.USERS_DIR / "1/a").write_text("x" * 5000)
        assert guest.screen_sockets(0)[0].parent.is_dir()
        guest.remove_account(0)
        assert os.listdir(system.USERS_DIR) == ["1"]
        guest.add_account(0, "routines/alpha", str(home))
        assert os.listdir(system.USERS_DIR / "0/runtime") == []
        """)
