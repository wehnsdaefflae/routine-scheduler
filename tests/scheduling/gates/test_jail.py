"""What a gate may touch. The checks read what they name and write nothing; the routine's own
predicate gets what its header declares and the routine was granted, whichever is less; and no
server setting widens either.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from gate_admission import earlier, fake_engine, finish, ok_run, script, skip_body, use
from rsched.core.paths import atomic_write_json, read_json
from rsched.permissions.capabilities import CONFIG_FILE
from rsched.sandbox import sandbox
from rsched.scheduling.gates import GateError, prepare

# ---- the checks -----------------------------------------------------------------------------


@pytest.fixture
def scratch_unmounted(monkeypatch):
    """Every jail mounts the temp dir writable, and a test's routine lives in it: without that
    mount the kernel's answer is about the routine's own directory."""
    if not sandbox.available():
        pytest.skip("Landlock unavailable on this kernel — the jail cannot engage")
    scratch, real = Path(tempfile.gettempdir()).resolve(), sandbox.toolchain

    def toolchain():
        ro, rw = real()
        return ro, [r for r in rw if not scratch.is_relative_to(Path(r).resolve())]

    monkeypatch.setattr(sandbox, "toolchain", toolchain)


@pytest.mark.usefixtures("scratch_unmounted")
def test_a_check_can_read_the_routines_files_and_change_none(setup_gate):
    """Its jail reads the routine's own directory, the state and the folders a check names, and
    writes nowhere in it, sealed or not."""
    cfg, server, _ = setup_gate
    state = cfg.dir / "state" / "phase.json"
    atomic_write_json(state, {"phase": "waiting"})
    (cfg.dir / "runs" / "20250101-000000").mkdir(parents=True)
    (cfg.dir / "runs" / "20250101-000000" / "result.md").write_text("old", encoding="utf-8")
    ok_run(cfg, earlier())
    use(cfg, {"kind": "state", "file": "state/phase.json", "key": "phase",
              "idle_values": ["waiting"]}, {"kind": "max_quiet", "days": 7})
    cmd, env, early = prepare.prepare_checks(cfg, server, {}, "gate-test:20990101-000000")
    assert early == ""
    probe = f"""
import pathlib
own = pathlib.Path({str(cfg.dir)!r})
print("read", "waiting" in (own / "state/phase.json").read_text())
for name in ("state/phase.json", "state/new.json", "scripts/admit.py"):
    try:
        (own / name).write_text("changed")
        print("wrote", name)
    except PermissionError:
        pass
try:
    print("history", (own / "runs/20250101-000000/result.md").read_text())
except PermissionError:
    pass
"""
    jail = cmd[:cmd.index("--") + 1]
    done = subprocess.run([*jail, sys.executable, "-I", "-c", probe], env=env, cwd=cfg.dir,
                          capture_output=True, text=True, timeout=60, check=False)
    assert done.stdout.splitlines() == ["read True"], done.stderr
    # and the checks themselves still answer from inside it
    answer = subprocess.run(cmd, env=env, cwd=cfg.dir, capture_output=True, text=True,
                            timeout=60, check=False)
    assert json.loads(answer.stdout)["decision"] == "skip", answer.stderr


@pytest.mark.usefixtures("scratch_unmounted")
def test_a_check_over_the_routines_own_directory_still_lists_it(setup_gate):
    """`paths: ["."]` names the directory itself, which the jail must let the check list."""
    cfg, server, _ = setup_gate
    ok_run(cfg, earlier())
    use(cfg, {"kind": "files_changed", "paths": ["."], "glob": "*.intake"},
        {"kind": "max_quiet", "days": 7})
    cmd, env, _early = prepare.prepare_checks(cfg, server, {}, "gate-test:20990101-000000")
    answer = subprocess.run(cmd, env=env, cwd=cfg.dir, capture_output=True, text=True,
                            timeout=60, check=False)
    assert json.loads(answer.stdout)["decision"] == "skip", answer.stdout + answer.stderr


# ---- the routine's own predicate ------------------------------------------------------------


@pytest.fixture
def jail_spec(monkeypatch):
    """The jail a predicate would run in, spelled out, on a host with or without Landlock."""
    monkeypatch.setattr(prepare.sandbox, "available", lambda: True)
    monkeypatch.setattr(prepare.sandbox.landlock, "abi_version", lambda: 6)
    return lambda cfg, server: prepare.prepare_script(cfg, server)[0]


@pytest.mark.parametrize("declaration", [None, "none", "ro", "unauthorized", "roots"])
def test_filesystem_declarations_intersect_grants(setup_gate, jail_spec, declaration):
    """The routine's own directory is only listed, with what may be read or written mounted beneath
    it: the gate builds its policy apart from a run's, so the seal is held here too."""
    cfg, server, _ = setup_gate
    first, second, forbidden = (cfg.dir.parent / n for n in ("first", "second", "forbidden"))
    for p in (first, second, forbidden):
        p.mkdir()
    cfg.fs_write_roots = [first, second]
    text = {None: "", "none": "fs: none", "ro": f"fs: ro {first}",
            "unauthorized": f"fs: rw {forbidden}", "roots": "fs: roots"}[declaration]
    script(cfg, f'"""gate\n{text}\n"""\n' + skip_body())
    spec = json.loads(jail_spec(cfg, server)[2])
    assert (str(first) in spec["ro"]) == (declaration == "ro")
    assert (str(first) in spec["rw"]) == (declaration == "roots")
    assert (str(second) in spec["rw"]) == (declaration == "roots")
    assert str(forbidden) not in spec["ro"] + spec["rw"]
    assert str(cfg.dir) in spec["ls"] and str(cfg.dir) not in spec["ro"]
    assert str(cfg.dir / "scripts") in spec["rw"]
    assert str(cfg.dir / CONFIG_FILE) not in spec["rw"]


@pytest.mark.parametrize("declaration", ["", "garbage", "ro relative", "none, roots", "none\nfs: roots"])
def test_an_fs_line_that_cannot_be_read_grants_nothing(setup_gate, declaration):
    cfg, server, _ = setup_gate
    script(cfg, f'"""gate\nfs: {declaration}\n"""\n' + skip_body())
    with pytest.raises(GateError, match="declaration"):
        prepare.prepare_script(cfg, server)


@pytest.mark.parametrize("mode", ["strict", "permissive", "off"])
def test_gate_never_silently_widens_sandbox(setup_gate, monkeypatch, mode):
    cfg, server, _ = setup_gate
    server.sandbox = mode
    script(cfg, skip_body())
    captured = {}
    def wrap(cmd, **kwargs):
        captured.update(kwargs)
        return cmd
    monkeypatch.setattr(prepare.sandbox, "wrap", wrap)
    prepare.prepare_script(cfg, server)
    assert captured["policy"].mode == "strict"


def test_the_gate_interpreter_keeps_env_and_user_site_isolation(setup_gate, jail_spec):
    """`-I` would also drop the script's own directory from the path, so its other two halves are
    spelled out: PYTHONPATH and the user site stay ignored."""
    cfg, server, _ = setup_gate
    script(cfg, skip_body())
    cmd = jail_spec(cfg, server)
    assert "-I" not in cmd
    assert cmd[-3:-1] == ["-E", "-s"]


async def test_a_predicate_gets_its_declared_and_granted_secrets_and_no_socket(setup_gate):
    """All in one gate process: a granted one, one of the routine's own, an optional one that was
    denied, one it never declared, a sibling module, and a port it may not bind."""
    cfg, _, runner = setup_gate
    home = cfg.dir.parents[1]
    (home / "secrets.env").write_text("TOKEN=central\nDENIED=central\nUNDECLARED=central\n")
    (home / "secrets.d").mkdir()
    (home / "secrets.d" / f"{cfg.slug}.env").write_text("OWN=owned\n")
    cfg.grants = {"secret:TOKEN": True, "secret:DENIED": False, "secret:UNDECLARED": True}
    (cfg.dir / "scripts" / "sibling.py").write_text('REASON = "the sibling answered"\n')
    script(cfg, '''"""gate — predicate
secrets: TOKEN, OWN, DENIED?
"""
import json, os, socket
from sibling import REASON
seen = {k: os.environ.get(k) for k in ("TOKEN", "OWN", "DENIED", "UNDECLARED")}
assert seen == {"TOKEN": "central", "OWN": "owned", "DENIED": None, "UNDECLARED": None}, seen
try:
    socket.socket().bind(("127.0.0.1", 0))
except PermissionError:
    print(json.dumps({"version": 1, "decision": "skip", "reason": REASON}))
''')
    _, run, st = await finish(runner, cfg)
    assert st["outcome"] == "skipped", (run.run_dir / "gate-stderr.txt").read_text()
    assert read_json(run.run_dir / "gate.json")["reason"] == "the sibling answered"


@pytest.mark.slow     # waits for a jailed interpreter to import the scheduler's API
@pytest.mark.parametrize(("uses", "decision"), [("uses: rsched-api\n", "skip"), ("", "error")])
async def test_a_predicate_reaches_the_scheduler_api_by_declaring_it(setup_gate, monkeypatch,
                                                                    uses, decision):
    """The gate's jail is composed apart from the script action's, and honours the same line."""
    cfg, _, runner = setup_gate
    fake_engine(monkeypatch, cfg)
    script(cfg, f'"""admit — is there work?\n\n{uses}net: none\n"""\n'
                "from rsched.api import DEFAULT_BUDGETS\nassert DEFAULT_BUDGETS\n" + skip_body())
    _, run, _ = await finish(runner, cfg)
    assert read_json(run.run_dir / "gate.json")["decision"] == decision
