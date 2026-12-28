"""What the kernel enforces of a jail spec: a throwaway child behind the real wrapper, and what it can
and cannot open. How a spec is composed is test_jail_composition.py's."""

import os
import subprocess
import sys

import pytest

from jail_builders import WRAPPER, base_spec, needs_landlock, run_jailed
from rsched.sandbox import landlock, rootseal

needs_net_abi = pytest.mark.skipif(
    landlock.abi_version() < landlock.NET_ABI,
    reason=f"TCP restriction needs Landlock ABI {landlock.NET_ABI}")


def _real_spec(*extra_rw: str) -> dict:
    """The builder's spec with the real paths, which are what the wrapper opens."""
    spec = base_spec(*extra_rw)
    return spec | {k: rootseal.resolved(spec[k]) for k in ("ro", "rw")}


@needs_landlock
def test_jailed_child_cannot_read_outside(tmp_path):
    secret = tmp_path / "outside" / "secret.txt"
    secret.parent.mkdir()
    secret.write_text("s3cret")
    r = run_jailed(_real_spec(), f"open({str(secret)!r}).read()")
    assert r.returncode != 0 and "PermissionError" in r.stderr


@needs_landlock
def test_jailed_child_reads_and_writes_inside(tmp_path):
    allowed = tmp_path / "work"
    allowed.mkdir()
    (allowed / "in.txt").write_text("data")
    r = run_jailed(_real_spec(str(allowed)),
                    f"p = {str(allowed)!r}; print(open(p + '/in.txt').read()); "
                    f"open(p + '/out.txt', 'w').write('done')")
    assert r.returncode == 0, r.stderr
    assert (allowed / "out.txt").read_text() == "done"


@needs_landlock
def test_ro_root_denies_write(tmp_path):
    visible = tmp_path / "ro"
    visible.mkdir()
    spec = _real_spec()
    spec["ro"].append(str(visible))
    r = run_jailed(spec, f"open({str(visible)!r} + '/x', 'w')")
    assert r.returncode != 0 and "PermissionError" in r.stderr


@needs_landlock
def test_ls_root_lists_its_entries_but_refuses_their_contents(tmp_path):
    """The third rights class the run-history depth is built on (`rundepth`)."""
    tree = tmp_path / "routine"
    (tree / "runs" / "20260101-000000").mkdir(parents=True)
    (tree / "runs" / "20260101-000000" / "status.json").write_text("{}")
    (tree / "notes.md").write_text("visible")
    spec = _real_spec()
    spec["ls"] = [str(tree)]
    r = run_jailed(spec, f"import os; print(sorted(os.listdir({str(tree)!r})))")
    assert r.returncode == 0, r.stderr
    assert "runs" in r.stdout and "notes.md" in r.stdout      # names, at the top
    deep = tree / "runs" / "20260101-000000"
    r = run_jailed(spec, f"import os; print(sorted(os.listdir({str(deep)!r})))")
    assert r.returncode == 0, r.stderr                        # and inherited downward
    assert "status.json" in r.stdout
    for target in (tree / "notes.md", deep / "status.json"):
        r = run_jailed(spec, f"open({str(target)!r}).read()")
        assert r.returncode != 0 and "PermissionError" in r.stderr, f"{target} was readable"


@needs_landlock
def test_an_ro_child_is_a_readable_hole_in_an_ls_parent(tmp_path):
    """Rights are ADDITIVE down the hierarchy, which is the other half of the carve: the
    permitted run directory is mounted `ro` INSIDE the list-only routine dir and is fully
    readable, while its sibling stays refused. Order of rule addition must not matter.
    """
    tree = tmp_path / "routine"
    allowed = tree / "runs" / "20260102-000000"
    refused = tree / "runs" / "20260101-000000"
    for d in (allowed, refused):
        d.mkdir(parents=True)
        (d / "status.json").write_text('{"state": "finished"}')
    spec = _real_spec()
    spec["ls"] = [str(tree)]
    spec["ro"].append(str(allowed))
    r = run_jailed(spec, f"print(open({str(allowed / 'status.json')!r}).read())")
    assert r.returncode == 0, r.stderr
    assert "finished" in r.stdout
    r = run_jailed(spec, f"open({str(refused / 'status.json')!r}).read()")
    assert r.returncode != 0 and "PermissionError" in r.stderr


@needs_net_abi
def test_net_none_denies_tcp_connect():
    spec = {**_real_spec(), "net": False}
    r = run_jailed(spec, "import socket; socket.create_connection(('127.0.0.1', 9), 1)")
    assert r.returncode != 0 and "PermissionError" in r.stderr


@needs_landlock
def test_jail_inherited_by_grandchildren(tmp_path):
    """Landlock survives fork+exec — a util shelling out (the gu dispatcher) stays jailed."""
    secret = tmp_path / "deep-secret.txt"
    secret.write_text("x")
    code = ("import subprocess, sys; "
            "r = subprocess.run([sys.executable, '-c', "
            "'import sys; print(open(sys.argv[1]).read())', sys.argv[1]], "
            "capture_output=True, text=True); "
            "sys.exit(0 if 'PermissionError' in r.stderr else 1)")
    r = run_jailed(_real_spec(), code, str(secret))
    assert r.returncode == 0, r.stderr + r.stdout


def test_wrapper_refuses_on_bad_spec():
    """The child wrapper NEVER runs the command when the jail can't close: garbage spec
    (and, on Landlock-less kernels, any spec) exits 97 without exec'ing."""
    r = subprocess.run([sys.executable, WRAPPER, "not-json", "--",
                        sys.executable, "-c", "print('leaked')"],
                       capture_output=True, text=True, timeout=60, check=False)
    assert r.returncode == landlock.EXIT_SANDBOX_FAILED
    assert "leaked" not in r.stdout and "sandbox:" in r.stderr
    r = subprocess.run([sys.executable, WRAPPER, "{}"],   # no `--` separator
                       capture_output=True, text=True, timeout=60, check=False)
    assert r.returncode == landlock.EXIT_SANDBOX_FAILED


def test_fs_mask_by_abi():
    assert landlock.fs_mask(0) == 0
    assert landlock.fs_mask(1) == (1 << 13) - 1
    assert landlock.fs_mask(3) == (1 << 15) - 1
    assert landlock.fs_mask(4) == (1 << 15) - 1        # ABI 4 adds net, no new fs bits
    assert landlock.fs_mask(5) == (1 << 16) - 1
    assert landlock.fs_mask(99) == (1 << 16) - 1       # future ABIs cap at what we know


def test_a_folder_is_opened_as_a_folder_before_a_rule_is_put_on_it(tmp_path, monkeypatch):
    """In the virtual machine a shared folder can be a mount that appears only when it is opened so.
    A rule put on the placeholder before allows nothing in the folder, and no host can show it."""
    (tmp_path / "data").mkdir()
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "link").symlink_to("data")
    entered, plain_open = [], os.open

    def spy(path, flags, *args, **kwargs):
        fd = plain_open(path, flags, *args, **kwargs)
        if flags & os.O_DIRECTORY:
            entered.append(path)
        return fd

    monkeypatch.setattr(os, "open", spy)
    os.close(landlock._open_real(str(tmp_path / "data")))
    assert entered == [part for part in str(tmp_path / "data").split("/") if part]
    os.close(landlock._open_real(str(tmp_path / "notes.txt")))
    with pytest.raises(landlock.SandboxApplyError):
        landlock._open_real(str(tmp_path / "link"))
