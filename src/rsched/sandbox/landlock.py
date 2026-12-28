"""A minimal Landlock binding (stdlib ctypes), in two roles that share one set of constants.

IMPORTED by `sandbox.py`, where `abi_version()` probes kernel support. EXECUTED as the child
wrapper — `python landlock.py SPEC… -- CMD ARGS…`, the spec's JSON in as many arguments as its
length needs — which applies no_new_privs and the spec's ruleset (`{"ro": [...], "rw": [...],
"ls": [...], "under": {dir: [names]}, "net": bool}`) to itself, then execs CMD in place. The
wrapper is STRICT: a spec it cannot apply prints the reason and exits 97, never running the
command bare. It imports nothing from this project, because it starts before the jail closes
and is part of the virtual machine's image. Only TCP is restrictable (`net: false`).
"""

from __future__ import annotations

# Hand-rolled: the PyPI `landlock` package lacks the ABI-4 network rules this jail needs.
import ctypes
import errno
import json
import os
import stat
import sys

# Syscall numbers are identical across x86_64/aarch64/riscv (added post-unification).
_SYS_CREATE_RULESET = 444
_SYS_ADD_RULE = 445
_SYS_RESTRICT_SELF = 446
_PR_SET_NO_NEW_PRIVS = 38
_CREATE_RULESET_VERSION = 1 << 0   # flags: query the kernel's Landlock ABI version
_RULE_PATH_BENEATH = 1

# Filesystem access rights (linux/landlock.h). The mask a kernel HANDLES grows with its
# ABI — handling a bit unknown to the kernel is EINVAL, so the mask is version-keyed.
FS_EXECUTE = 1 << 0
FS_WRITE_FILE = 1 << 1
FS_READ_FILE = 1 << 2
FS_READ_DIR = 1 << 3
FS_TRUNCATE = 1 << 14              # ABI ≥ 3
FS_IOCTL_DEV = 1 << 15             # ABI ≥ 5
_FS_MASK_BY_ABI = {1: (1 << 13) - 1, 2: (1 << 14) - 1, 3: (1 << 15) - 1,
                   4: (1 << 15) - 1, 5: (1 << 16) - 1}
ACCESS_RO = FS_EXECUTE | FS_READ_FILE | FS_READ_DIR
# LIST-ONLY: a directory's ENTRIES are readable, its files' CONTENTS are not. Landlock has no
# deny rule — a nested rule only ADDS rights — so a tree with a hole in it cannot be expressed
# by subtracting from ACCESS_RO: the parent is granted this and the permitted children
# ACCESS_RO. Names stay enumerable at any depth while an open of a file beneath gets EACCES.
ACCESS_LS = FS_READ_DIR
# Rights that may appear in a rule whose target is a regular FILE (dir-only rights on a
# file rule are EINVAL).
_FILE_RIGHTS = FS_EXECUTE | FS_WRITE_FILE | FS_READ_FILE | FS_TRUNCATE | FS_IOCTL_DEV

# TCP network rights (ABI ≥ 4). Handled with NO rules added = denied entirely.
NET_BIND_TCP = 1 << 0
NET_CONNECT_TCP = 1 << 1
NET_ABI = 4

#: The longest piece of a spec in one argument: the kernel takes 128 KiB, its NUL included.
_PIECE = 120 * 1024

EXIT_SANDBOX_FAILED = 97   # the wrapper's "jail could not close" exit code
EXIT_NOT_COMPOSED = 2   # what a runner reports for a command whose jail was refused before it
REFUSED = "sandbox: "   # opens the message of either, which is how the two are told from a failure

_abi: int | None = None


class _RulesetAttr(ctypes.Structure):
    _fields_ = (("handled_access_fs", ctypes.c_uint64),
                ("handled_access_net", ctypes.c_uint64))


class _PathBeneathAttr(ctypes.Structure):
    # The kernel declares landlock_path_beneath_attr `__attribute__((packed))`: a u64 then an
    # s32, twelve bytes with no tail padding, which `_pack_ = 1` reproduces. `_layout_` names
    # the packed layout explicitly because newer ctypes warns instead of inferring it; "ms" is
    # byte-identical to the GCC packing for these two fields, which the size check below pins.
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = (("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32))


# Twelve is the ABI's own number, checked at import because the alternative is silent: a layout
# with tail padding would hand the kernel a 16-byte struct for a 12-byte call. Not an `assert`:
# this must survive -O.
if ctypes.sizeof(_PathBeneathAttr) != 12:
    raise RuntimeError(
        f"landlock_path_beneath_attr must be 12 bytes, this interpreter lays it out as "
        f"{ctypes.sizeof(_PathBeneathAttr)}; the sandbox would be accepted and not enforced")


class SandboxApplyError(OSError):
    """A Landlock step failed — the jail could not close as specified."""


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def abi_version() -> int:
    """The kernel's Landlock ABI version, probed once; 0 when unavailable (a non-Linux kernel,
    Landlock not in the LSM list, or a seccomp filter blocking the syscall).
    """
    global _abi  # noqa: PLW0603 — one-probe cache: kernel support cannot change mid-process
    if _abi is None:
        _abi = 0
        if sys.platform == "linux":
            try:
                version = _libc().syscall(_SYS_CREATE_RULESET, None, 0, _CREATE_RULESET_VERSION)
                _abi = max(0, int(version))
            except OSError:
                _abi = 0
    return _abi


def fs_mask(abi: int) -> int:
    """Every filesystem access right the given ABI handles."""
    return _FS_MASK_BY_ABI[min(abi, max(_FS_MASK_BY_ABI))] if abi >= 1 else 0


def _check(result: int, step: str) -> None:
    if result < 0:
        err = ctypes.get_errno()
        raise SandboxApplyError(err, f"{step}: {os.strerror(err)}")


def encode(spec: dict) -> list[str]:
    """`spec` as the wrapper's leading arguments. The command line carries it, however long: no
    other process can change it on the way, and nothing is left to remove when a launch fails.
    """
    text = json.dumps(spec, separators=(",", ":"))
    return [text[i:i + _PIECE] for i in range(0, len(text), _PIECE)]


def decode(argv: list[str]) -> tuple[dict, list[str]] | None:
    """`(spec, CMD ARGS…)` of the wrapper's arguments, or None when they are not `SPEC… -- CMD…`.
    Raises `ValueError` for a spec that is no JSON object.
    """
    if "--" not in argv[1:-1]:
        return None
    at = argv.index("--")
    spec = json.loads("".join(argv[:at]))
    if not isinstance(spec, dict):
        raise ValueError("the spec is not an object")  # noqa: TRY004 — malformed input, like bad JSON
    return spec, argv[at + 1:]


def _open_entry(name: str, dir_fd: int) -> int:
    """An fd on the entry `name`, itself when it is a link. A folder is opened AS one: in the
    virtual machine a shared folder may be another mount that appears only then, and a rule put on
    what is there before would hold for an empty placeholder and not for the folder.
    """
    flags = os.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        return os.open(name, flags | os.O_DIRECTORY, dir_fd=dir_fd)
    except NotADirectoryError:
        return os.open(name, flags, dir_fd=dir_fd)


def _open_real(path: str) -> int:
    """An fd on `path`, reached through no symbolic link. The spec names real paths, so a link met
    here was put there after the jail was composed and leads somewhere nobody judged.
    """
    fd = os.open("/", os.O_PATH | os.O_CLOEXEC)
    for part in path.split("/"):
        if part:
            try:
                entry = _open_entry(part, fd)
            finally:
                os.close(fd)
            fd = entry
            if stat.S_ISLNK(os.fstat(fd).st_mode):
                os.close(fd)
                raise SandboxApplyError(errno.ELOOP, f"{path} was replaced by a symbolic link "
                                                     f"while the jail was being built")
    return fd


def _add_path_rule(libc: ctypes.CDLL, ruleset_fd: int, path: str, access: int) -> None:
    """Allow `access` beneath the real `path` (`_open_real`)."""
    try:
        parent_fd = _open_real(path)
    except SandboxApplyError:
        raise
    except OSError:
        return   # a listed path that does not exist grants nothing
    _add_rule(libc, ruleset_fd, path, parent_fd, access)


def _add_rule(libc: ctypes.CDLL, ruleset_fd: int, path: str, parent_fd: int, access: int) -> None:
    """Allow `access` beneath the open `parent_fd`, which is closed. A link grants nothing."""
    try:
        mode = os.fstat(parent_fd).st_mode
        if stat.S_ISLNK(mode):
            return
        if not stat.S_ISDIR(mode):
            access &= _FILE_RIGHTS
        if not access:
            return
        attr = _PathBeneathAttr(access, parent_fd)
        _check(libc.syscall(_SYS_ADD_RULE, ruleset_fd, _RULE_PATH_BENEATH,
                            ctypes.byref(attr), 0), f"landlock_add_rule({path})")
    finally:
        os.close(parent_fd)


def _add_entry_rules(libc: ctypes.CDLL, ruleset_fd: int, parent: str, names: list[str],
                     access: int) -> None:
    """Allow `access` beneath each of `parent`'s entries `names`, none on `parent` itself."""
    try:
        dir_fd = _open_real(parent)
    except SandboxApplyError:
        raise
    except OSError:
        return
    try:
        for name in names:
            try:
                fd = _open_entry(name, dir_fd)
            except OSError:
                continue
            _add_rule(libc, ruleset_fd, f"{parent}/{name}", fd, access)
    finally:
        os.close(dir_fd)


def apply(ro: list[str], rw: list[str], *, net: bool, ls: list[str] | None = None,
          under: dict[str, list[str]] | None = None) -> None:
    """Restrict the CURRENT process and every descendant: read and execute beneath each `ro`
    path, full access beneath each `rw` path and each entry `under` names of a directory,
    LIST-ONLY beneath each `ls` path (`ACCESS_LS`), everything else denied; `net=False` also
    denies all TCP bind and connect. Every path is a real one, opened through no link. Raises
    `SandboxApplyError` when the kernel cannot enforce the spec — never a weaker jail.

    Rights are additive down the hierarchy, so rule order does not matter.
    """
    abi = abi_version()
    if abi < 1:
        raise SandboxApplyError(0, "Landlock is unavailable on this kernel")
    if not net and abi < NET_ABI:
        raise SandboxApplyError(
            0, f"net restriction needs Landlock ABI {NET_ABI}, kernel has {abi}")
    handled_fs = fs_mask(abi)
    attr = _RulesetAttr(handled_fs, 0 if net else NET_BIND_TCP | NET_CONNECT_TCP)
    size = ctypes.sizeof(_RulesetAttr) if abi >= NET_ABI else ctypes.sizeof(ctypes.c_uint64)
    libc = _libc()
    ruleset_fd = libc.syscall(_SYS_CREATE_RULESET, ctypes.byref(attr), size, 0)
    _check(ruleset_fd, "landlock_create_ruleset")
    try:
        for path in ls or ():
            _add_path_rule(libc, ruleset_fd, path, ACCESS_LS & handled_fs)
        for path in ro:
            _add_path_rule(libc, ruleset_fd, path, ACCESS_RO & handled_fs)
        for path in rw:
            _add_path_rule(libc, ruleset_fd, path, handled_fs)
        for parent, names in (under or {}).items():
            _add_entry_rules(libc, ruleset_fd, parent, names, handled_fs)
        _check(libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0), "prctl(no_new_privs)")
        _check(libc.syscall(_SYS_RESTRICT_SELF, ruleset_fd, 0), "landlock_restrict_self")
    finally:
        os.close(ruleset_fd)


def _real_paths(spelled: list[str] | None, real: dict[str, str]) -> list[str]:
    """Each path as the one it really is by `real`. In a guest that one may not exist and the
    spelled one be the mount, so the spelled one is taken then, if it is no link itself.
    """
    out = []
    for path in spelled or []:
        at = real.get(path, path)
        out.append(path if not os.path.lexists(at) and os.path.realpath(path) == path else at)
    return out


def refusal(code: int, err: str) -> str:
    """Why the jail did not run a command, or "" when `code` and `err` are the command's own."""
    if code in (EXIT_SANDBOX_FAILED, EXIT_NOT_COMPOSED) and str(err).startswith(REFUSED):
        return str(err).removeprefix(REFUSED).strip()
    return ""


def main(argv: list[str]) -> int:
    """The child wrapper: `landlock.py SPEC… -- CMD ARGS…` — jail, then exec."""
    try:
        if (decoded := decode(argv)) is None:
            sys.stderr.write("usage: landlock.py '<spec-json>' -- CMD [ARGS…]\n")
            return EXIT_SANDBOX_FAILED
        spec, cmd = decoded
        real = spec.get("real") or {}
        apply(_real_paths(spec.get("ro"), real), spec.get("rw") or [], net=bool(spec.get("net")),
              ls=_real_paths(spec.get("ls"), real), under=spec.get("under"))
    except (ValueError, SandboxApplyError) as exc:
        why = getattr(exc, "strerror", None) or exc
        sys.stderr.write(f"{REFUSED}{why}. The command was not run.\n")
        return EXIT_SANDBOX_FAILED
    try:
        os.execvp(cmd[0], cmd)  # noqa: S606 — the whole point: exec the command inside the jail
    except OSError as exc:
        sys.stderr.write(f"sandbox: cannot exec {cmd[0]!r}: {exc}\n")
        return 127


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
