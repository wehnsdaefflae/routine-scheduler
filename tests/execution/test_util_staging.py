"""A util candidate is selftested OUT of the live path and installed only when it passes: no caller ever
meets untested text, and a failure at any point leaves the library as it was."""

import os
from types import SimpleNamespace

import pytest

from helpers import needs_uv
from rsched.core.ids import is_slug
from rsched.engine.actions import authoring
from rsched.execution import utils_run, utils_stage
from rsched.git import libgit
from rsched.sandbox import sandbox
from rsched.utils import catalog, library

pytestmark = needs_uv

OFF = sandbox.SandboxPolicy(mode="off")

#: A marker that appears in the CANDIDATE's body and in no installed util, so a probe can say
#: whether what it found at `utils/<name>/main.py` was its own untested text.
MARKER = "CANDIDATE-BODY"

ADDER = '''# /// script
# dependencies = []
# ///
"""adder — add two integers. usage: gu adder A B [--json]
tags: test
net: none
fs: none
"""
import json, sys

if "--selftest" in sys.argv:
    assert 2 + 3 == 5
    print("selftest: ok", file=sys.stderr)
    sys.exit(0)
print(json.dumps({"sum": int(sys.argv[1]) + int(sys.argv[2])}))
'''

#: A REVISION of `adder` whose selftest fails — and which first reports whether the live
#: library already holds it.
PROBE_REVISION = f'''# /// script
# dependencies = []
# ///
"""adder — report what the live library holds, then fail. usage: gu adder A B
tags: test
net: none
fs: none
"""
import os, pathlib, sys

MARKER = "{MARKER}"

if "--selftest" in sys.argv:
    live = pathlib.Path(os.environ["GLOBAL_UTILS_HOME"]) / "utils" / "adder" / "main.py"
    text = live.read_text(encoding="utf-8") if live.is_file() else ""
    print("live-holds-candidate: " + ("yes" if MARKER in text else "no"))
    print("live-exists: " + ("yes" if live.is_file() else "no"))
    sys.exit(3)
print("adder")
'''

#: A CREATION whose selftest fails — the live library must not even have the directory.
PROBE_CREATION = f'''# /// script
# dependencies = []
# ///
"""fresh-util — report whether the live library holds it yet, then fail. usage: gu fresh-util
tags: test
net: none
fs: none
"""
import os, pathlib, sys

MARKER = "{MARKER}"

if "__main__" == __name__ and "--selftest" in sys.argv:
    live = pathlib.Path(os.environ["GLOBAL_UTILS_HOME"]) / "utils" / "fresh-util" / "main.py"
    print("live-exists: " + ("yes" if live.is_file() else "no"))
    sys.exit(4)
'''


#: Calls a sibling through `gu` in its selftest — the case a temporary library home would
#: break, and the reason the candidate is staged INSIDE the live library.
SIBLING_CALLER = '''# /// script
# dependencies = []
# ///
"""doubler — double N by calling the adder util. usage: gu doubler N
tags: test
calls: adder
net: none
fs: none
"""
import json, subprocess, sys

def run(n):
    out = subprocess.run(["gu", "adder", str(n), str(n)], capture_output=True, text=True)
    return json.loads(out.stdout)["sum"]

if "--selftest" in sys.argv:
    assert run(4) == 8, "doubler broken"
    print("selftest: ok", file=sys.stderr)
    sys.exit(0)
print(run(int(sys.argv[1])))
'''


def _kw(tmp_path):
    return {"policy": OFF, "routines_home": tmp_path / "routines"}


def _staging_dirs(home):
    return [d.name for d in (home / "utils").iterdir()
            if d.name.startswith(library.STAGING_PREFIX)]


def _library(tmp_path):
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    return home


@pytest.mark.slow     # waits for two util runs through uv
def test_live_library_never_holds_a_failing_revision_while_it_is_tested(tmp_path):
    """The candidate's own selftest looks at the live library and must NOT find itself there: an
    end-state check would pass for a text installed first and rolled back after. Nothing is
    committed."""
    home = _library(tmp_path)
    ok, _ = utils_stage.write_selftested(home, "adder", ADDER, message="create adder",
                                         **_kw(tmp_path))
    assert ok
    head = libgit.git(home, "rev-parse", "HEAD").stdout

    ok, out = utils_stage.write_selftested(home, "adder", PROBE_REVISION, message="revise",
                                           **_kw(tmp_path))
    assert not ok and "exit 3" in out
    assert "live-holds-candidate: no" in out
    assert "live-exists: yes" in out              # the working util kept serving callers
    assert library.read_util(home, "adder") == ADDER
    assert libgit.git(home, "rev-parse", "HEAD").stdout == head
    assert not _staging_dirs(home)                 # nothing left behind


def test_live_library_never_holds_a_failing_creation_while_it_is_tested(tmp_path):
    """A creation has no `previous` to restore: the live dir must never exist at all, during
    the selftest as much as after it."""
    home = _library(tmp_path)
    ok, out = utils_stage.write_selftested(home, "fresh-util", PROBE_CREATION,
                                           message="create fresh-util", **_kw(tmp_path))
    assert not ok and "exit 4" in out
    assert "live-exists: no" in out
    assert not library.util_dir(home, "fresh-util").exists()
    assert not _staging_dirs(home)


@pytest.mark.slow     # waits for two util runs through uv
def test_a_green_candidate_is_installed_and_committed(tmp_path):
    home = _library(tmp_path)
    ok, out = utils_stage.write_selftested(home, "adder", ADDER, message="create adder",
                                           **_kw(tmp_path))
    assert ok, out
    assert library.read_util(home, "adder") == ADDER
    assert libgit.git(home, "log", "-1", "--format=%s").stdout.strip() == "create adder"
    code, stdout, _ = utils_run.run_util(home, "adder", ["2", "3"], policy=OFF)
    assert code == 0 and '"sum": 5' in stdout     # installed under its REAL name, runnable
    assert not _staging_dirs(home)


@pytest.mark.slow     # waits for three util runs through uv
def test_a_staged_candidate_still_reaches_its_siblings(tmp_path):
    """Siblings called through `gu` resolve from the library the dispatcher lives in. Staged inside
    the live library they resolve; in a temporary library of its own a good util would fail for the
    wrong reason."""
    home = _library(tmp_path)
    assert utils_stage.write_selftested(home, "adder", ADDER, message="create adder",
                                        **_kw(tmp_path))[0]
    ok, out = utils_stage.write_selftested(home, "doubler", SIBLING_CALLER,
                                           message="create doubler", **_kw(tmp_path))
    assert ok, out
    assert library.read_util(home, "doubler") == SIBLING_CALLER


def test_a_candidates_own_declarations_are_what_the_staged_run_uses(tmp_path, monkeypatch):
    """The staged run reads the CANDIDATE's header: a `net: outbound` one gets its dependency
    install at the staged path, before the selftest's clock starts."""
    home = _library(tmp_path)
    outbound = ADDER.replace("net: none", "net: outbound")
    prewarmed: list[str] = []
    monkeypatch.setattr(utils_run, "prewarm_script_deps",
                        lambda script, policy, _home, **_kw: prewarmed.append(script))
    monkeypatch.setattr(utils_run, "run_util", lambda *a, **k: (0, "", "selftest: ok"))
    ok, _ = utils_stage.write_selftested(home, "adder", outbound, message="create adder",
                                         **_kw(tmp_path))
    assert ok
    assert len(prewarmed) == 1
    assert library.STAGING_PREFIX in prewarmed[0]   # the candidate's path, not the live one
    assert prewarmed[0].endswith("/main.py")


def test_an_exception_inside_the_selftest_leaves_the_library_untouched(tmp_path, monkeypatch):
    """A raise inside the runner, as from an aborted run, needs no rollback write that could itself
    fail."""
    home = _library(tmp_path)
    assert utils_stage.write_selftested(home, "adder", ADDER, message="create adder",
                                        **_kw(tmp_path))[0]

    def boom(*_a, **_k):
        raise OSError("the runner died")

    monkeypatch.setattr(utils_run, "selftest", boom)
    with pytest.raises(OSError, match="the runner died"):
        utils_stage.write_selftested(home, "adder", PROBE_REVISION, message="revise",
                                     **_kw(tmp_path))
    assert library.read_util(home, "adder") == ADDER
    assert not _staging_dirs(home)


def test_a_staged_candidate_is_invisible_to_every_discovery_surface(tmp_path):
    """A candidate is a real util dir while it is tested, so the catalog must not show it:
    `list_utils` is what the catalog, the library impact report and the sandbox's
    private-store subtraction all read."""
    home = _library(tmp_path)
    library.write_util_file(home, utils_stage.staging_name("adder"), ADDER)
    assert catalog.list_utils(home) == []
    assert "adder" not in catalog.catalog_text(home)


def test_two_concurrent_authors_cannot_collide_or_see_each_other(tmp_path):
    """Two routines (or two web PUTs in one process) may author at once: the staged slug
    carries the pid AND a random token, so one candidate's temporary state can never be read
    as another's."""
    names = {utils_stage.staging_name("adder") for _ in range(50)}
    assert len(names) == 50
    assert all(n.startswith(library.STAGING_PREFIX) for n in names)
    assert all(is_slug(n) for n in names)        # write_util_file/run_util refuse a non-slug


def test_crash_residue_is_swept_but_a_live_candidate_is_not(tmp_path):
    """A process killed between the staged write and its `finally` leaves a dir behind. The
    next transaction sweeps what is older than the cutoff — and nothing younger, so it can
    never delete a candidate another author is testing right now."""
    home = _library(tmp_path)
    old = utils_stage.staging_name("adder")
    fresh = utils_stage.staging_name("other")
    for staged in (old, fresh):
        library.write_util_file(home, staged, ADDER)
    aged = library.util_dir(home, old)
    stale_stamp = aged.stat().st_mtime - utils_stage.STALE_AFTER_S - 60
    os.utime(aged, (stale_stamp, stale_stamp))

    assert utils_stage.sweep_stale(home) == [old]
    assert not library.util_dir(home, old).exists()
    assert library.util_dir(home, fresh).exists()


def test_the_staging_prefix_is_refused_as_a_util_name():
    """The prefix is RESERVED: a util actually named that way would be hidden from the catalog
    and swept by the next author's stale sweep."""
    loop = SimpleNamespace(ctx=SimpleNamespace(depth=0))
    result = authoring.handle_write_util(
        loop, {"kind": "write_util", "name": f"{library.STAGING_PREFIX}sneaky",
               "content": ADDER}, 0.0)
    assert result["declined"] is True
    assert "reserved" in result["reason"]
