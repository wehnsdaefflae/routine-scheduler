"""A REAL guest boot for one selected util call, where this host can start one (the engine
container with its guest image, `/dev/kvm` and taps): the call runs under the guest's own
kernel, the operator's credential stores are absent, and the routine's sealed files stay sealed."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from rsched.execution import utils_run
from rsched.sandbox import sandbox, sandboxprofile

pytestmark = pytest.mark.skipif(bool(sandboxprofile.vm_available()),
                                reason=f"no guest here: {sandboxprofile.vm_available()}")

_PROBE = '''# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""probe — what the call can see.

usage: gu probe <own_dir>
net: outbound
fs: roots
secrets: (none)
"""
import json, sys
from pathlib import Path
own = Path(sys.argv[1])
seen = {"init": Path("/proc/1/cmdline").read_bytes().split(b"\\0")[0].decode(),
        "claude": (Path.home() / ".claude").exists()}
for name in ("routine.yaml", "state/out.txt"):
    try:
        (own / name).write_text("guest")
        seen[name] = "wrote"
    except OSError:
        seen[name] = "refused"
print(json.dumps(seen))
'''


@pytest.fixture
def own():
    """A routine dir OUTSIDE the temp dir: the jail grants that whole tree writable, which would
    undo the own-dir carve this test is about — on the host as much as in the guest."""
    if Path.home().resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
        pytest.skip("HOME is inside the temp dir, so no routine dir can sit outside it")
    try:
        path = Path(tempfile.mkdtemp(prefix="rsvm-live-", dir=Path.home()))
    except OSError as exc:      # a routine run's own jail grants HOME's subtrees, never HOME
        pytest.skip(f"HOME is not writable here ({exc}), so this fixture cannot be built")
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_a_selected_call_runs_in_a_guest_that_keeps_the_jails_seals(tmp_path, own):
    lib = tmp_path / "lib"
    (lib / "utils" / "probe").mkdir(parents=True)
    (lib / "utils" / "probe" / "main.py").write_text(_PROBE)
    (own / "state").mkdir(parents=True)
    (own / "routine.yaml").write_text("x: 1\n")
    policy = sandbox.SandboxPolicy(mode="strict", vm_isolation="strict", own_dir=own)
    code, out, err = utils_run.run_util(lib, "probe", [str(own)], policy=policy, cwd=own,
                                        timeout=120)
    assert code == 0, err
    seen = json.loads(out)
    assert seen["init"] == "/.vm/busybox" and seen["claude"] is False
    assert seen["routine.yaml"] == "refused" and seen["state/out.txt"] == "wrote"
    assert (own / "routine.yaml").read_text() == "x: 1\n"
    assert (own / "state" / "out.txt").read_text() == "guest"
    assert not list(Path.home().joinpath(".local/share/rsched-vm").glob("call-*"))
