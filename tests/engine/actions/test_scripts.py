"""The routine's own scripts/ — header parsing (secrets, network, declared util calls, the misdeclared
and undeclared shapes), the declared-only environment and the `script` action end to end."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

from helpers import routine_yaml, server_for, transcript_events
from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_yaml
from rsched.engine.actions.validate import validate_action
from rsched.engine.loop.runtime import run_routine
from rsched.execution import scriptenv, scripts
from rsched.permissions.capabilities import GATED_KINDS
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.runs.transcript import read_events
from rsched.sandbox import sandbox
from script_builders import SCRIPT
from scripted_endpoint import finish

TS = "20260708-070000"
CALLER = '''# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""caller — probes the util-library handle a declared `calls:` line earns.

net: none
fs: roots
secrets: (none)
calls: mailer
"""
import json
import os
import subprocess

r = subprocess.run(["gu", "mailer"], check=False, capture_output=True, text=True)
print(json.dumps({"gu_home": os.environ.get("GLOBAL_UTILS_HOME"),
                  "mail_key": os.environ.get("MAIL_KEY"),
                  "dispatched": r.stdout.strip()}))
'''
UTIL = '''"""{name} — a library util for the scripts tests.

usage: gu {name}
tags: test
calls: {calls}
secrets: {secrets}
net: {net}
"""
print("{name}")
'''
STORE_UTIL = '''"""mailer — a util with a PRIVATE STORE, for the scripts tests.

usage: gu mailer
tags: test
calls: (none)
secrets: (none)
net: none
fs: roots, rw $MAIL_STORE
"""
print("mailer")
'''
VAR, VALUE = "BROWSER_CDP_TOKEN", "daemon-only-credential"
PROBE = (f"\nimport os\nvalue = os.environ.get('{VAR}', '')\n"
         "print('length', len(value))\nprint('value', value)\n")


def _routine(tmp_path):
    d = tmp_path / "r"
    (d / "scripts").mkdir(parents=True)
    (d / "scripts" / "probe.py").write_text(SCRIPT, encoding="utf-8")
    return d


def _lib(tmp_path, utils=()):
    """A minimal util library: <home>/utils/<name>/main.py, the layout `utils/library.py` reads,
    plus the `gu` dispatcher that sits at the library root — what a script's declared
    `calls:` line puts on PATH. The stub just echoes the util it was asked for, which is
    all the scripts side needs to prove: the handle resolved.
    """
    home = tmp_path / "lib"
    home.mkdir(parents=True, exist_ok=True)
    gu = home / "gu"
    gu.write_text('#!/bin/sh\necho "dispatched $1"\n', encoding="utf-8")
    gu.chmod(0o755)
    for name, calls, secrets, net in utils:
        d = home / "utils" / name
        d.mkdir(parents=True)
        (d / "main.py").write_text(
            UTIL.format(name=name, calls=calls or "(none)", secrets=secrets or "(none)",
                        net=net), encoding="utf-8")
    return home


def _rendered(obs: dict) -> str:
    """One refusal observation as the model sees it — through BOTH paths that render one."""
    from rsched.engine.loop.history import replay_messages
    from rsched.engine.observations.render import format_observation

    direct = format_observation(obs)
    messages, _last_turn, _records = replay_messages(
        [{"type": "observation", "payload": obs, "turn": 1}])
    assert [m["content"] for m in messages] == [direct]
    return direct


def test_list_and_needs_from_own_header(tmp_path):
    d = _routine(tmp_path)
    have = scripts.list_scripts(d)
    assert [s["name"] for s in have] == ["probe"]
    assert "env and args probe" in have[0]["summary"]
    declared, net, optional = scripts.needs(d, "probe", _lib(tmp_path))
    assert declared == {"PROC_TOKEN", "OPT_TOKEN"}
    assert optional == {"OPT_TOKEN"} and net is False
    assert scripts.declared_calls(d, "probe") == []
    assert scripts.list_scripts(tmp_path / "empty") == []


def test_needs_resolves_declared_util_calls(tmp_path):
    """A script and the utils it declares share ONE jail and ONE env, so the script
    inherits their secrets and their network without redeclaring either — the same
    transitive rule a util's own `calls:` siblings obey (calltree.util_needs). And the
    optional/required merge is the strict one: one REQUIRED declaration anywhere in the
    tree makes a name required, even where another declarer marked it `?`.
    """
    home = _lib(tmp_path, [("mailer", "smtp", "MAIL_KEY, OPT_TOKEN?", "none"),
                           ("smtp", None, "SMTP_PASS", "outbound")])
    d = _routine(tmp_path)
    (d / "scripts" / "caller.py").write_text(CALLER, encoding="utf-8")
    declared, net, optional = scripts.needs(d, "caller", home)
    # mailer's own secrets AND its smtp sibling's, two levels down
    assert declared == {"MAIL_KEY", "OPT_TOKEN", "SMTP_PASS"}
    assert optional == {"OPT_TOKEN"}
    assert net is True                      # inherited from the outbound grandchild
    assert scripts.declared_calls(d, "caller") == ["mailer"]
    # the script's OWN required declaration wins over a callee's `?`
    both = CALLER.replace("secrets: (none)", "secrets: OPT_TOKEN")
    (d / "scripts" / "strict.py").write_text(both, encoding="utf-8")
    _declared, _net, optional = scripts.needs(d, "strict", home)
    assert optional == set()
    # …and so does its own `?` over a callee's REQUIRED one (R1818): the script knows which of
    # its code paths reach that util, so it may declare the credential optional and run the
    # rest prompt-free — the callee's "required" only ever meant "required when I run".
    lax = CALLER.replace("secrets: (none)", "secrets: SMTP_PASS?")
    (d / "scripts" / "lax.py").write_text(lax, encoding="utf-8")
    declared, _net, optional = scripts.needs(d, "lax", home)
    assert "SMTP_PASS" in declared and optional == {"OPT_TOKEN", "SMTP_PASS"}


def test_call_problems_refuse_undeclared_and_unknown_utils(tmp_path):
    """Both ways the declaration can be wrong leave the script running WITHOUT the access
    it needs, so both are refused at the header instead of failing obscurely at the first
    blocked socket: a `gu` exec the `calls:` line never names, and a declared util the
    library does not have.
    """
    home = _lib(tmp_path, [("mailer", None, None, "none")])
    d = _routine(tmp_path)
    (d / "scripts" / "caller.py").write_text(CALLER, encoding="utf-8")
    assert scripts.call_problems(d, "caller", home) == []
    sneaky = CALLER.replace("calls: mailer", "calls: (none)")
    (d / "scripts" / "sneaky.py").write_text(sneaky, encoding="utf-8")
    assert "mailer" in scripts.call_problems(d, "sneaky", home)[0]
    ghost = CALLER.replace("calls: mailer", "calls: mailer, nosuch")
    (d / "scripts" / "ghost.py").write_text(ghost, encoding="utf-8")
    assert "nosuch" in " ".join(scripts.call_problems(d, "ghost", home))
    assert scripts.call_problems(d, "gone", home) == []      # missing file: no crash

    from rsched.engine.actions.scriptcall import do_script

    class _Ctx:
        depth = 0           # a top-level run
        class routine:  # noqa: N801 — mirrors ctx.routine attribute shape
            dir = d

        class server:  # noqa: N801 — mirrors ctx.server attribute shape
            libraries_home = home
    obs = do_script({"kind": "script", "name": "sneaky"}, _Ctx)
    assert "mailer" in obs["error"] and "calls:" in obs["error"]  # the fix is taught
    assert _rendered(obs) == f"OBSERVATION (script sneaky NOT run): {obs['error']}"


def test_misdeclared_engine_keys_in_pep723_block(tmp_path):
    """`secrets = [...]` or `net = "outbound"` inside the PEP 723 block is a plausible guess the
    engine never reads, so the action refuses it by name instead of the script failing at its first
    env read or socket."""
    d = _routine(tmp_path)
    assert scripts.misdeclared(d, "probe") == []          # docstring form: clean
    bad = SCRIPT.replace("# dependencies = []",
                         '# dependencies = ["requests"]\n'
                         '# secrets = ["FTP_SOURCES"]\n'
                         '# net = "outbound"')
    (d / "scripts" / "publish.py").write_text(bad, encoding="utf-8")
    assert scripts.misdeclared(d, "publish") == ["net", "secrets"]
    assert scripts.misdeclared(d, "gone") == []           # missing file: no crash

    from rsched.engine.actions.scriptcall import do_script

    class _Ctx:
        depth = 0           # a top-level run
        class routine:  # noqa: N801 — mirrors ctx.routine attribute shape
            dir = d
    obs = do_script({"kind": "script", "name": "publish"}, _Ctx)
    assert "error" in obs and "PEP 723" in obs["error"]
    assert "secrets: FTP_SOURCES" in obs["error"]         # the fix is taught, not implied
    assert _rendered(obs) == f"OBSERVATION (script publish NOT run): {obs['error']}"


def test_run_script_declared_env_and_venv(tmp_path, monkeypatch):
    """The env is what the CALLER composed from the script's DECLARED grants; everything
    else in the store is scrubbed, and a script declaring NO `calls:` gets no library
    handle at all (no GLOBAL_UTILS_HOME, no gu on PATH) — util access is declared-only."""
    d = _routine(tmp_path)
    monkeypatch.setattr("rsched.secrets.store.load_secrets",
                        lambda: {"OTHER_KEY": "not-granted"})
    monkeypatch.setenv("OTHER_KEY", "leaked-via-daemon-env")
    policy = sandbox.SandboxPolicy(mode="off")
    lib = tmp_path / "lib"
    code, out, err = scripts.run_script(
        d, "probe", ["a", "b"], policy=policy, libraries_home=lib,
        env_secrets={"PROC_TOKEN": "t-1", "OPT_TOKEN": "o-1"})
    assert code == 0, err
    data = json.loads(out)
    # declared secrets injected, the undeclared store key scrubbed, args pass through,
    # and no util-library handle reaches the child
    assert data == {"args": ["a", "b"], "token": "t-1", "opt": "o-1", "other": None,
                    "gu_home": None}
    # it declares no dependencies, so F764 builds it no venv at all: the daemon's own
    # interpreter ran it, and there is nothing to keep out of the `git add -A` autocommit
    assert not list(d.glob("**/.venv"))
    assert not (d / ".gitignore").exists()
    # a secret the caller did not pass is simply absent
    code, out, err = scripts.run_script(d, "probe", [], policy=policy,
                                        libraries_home=lib,
                                        env_secrets={"PROC_TOKEN": "t-2"})
    assert code == 0, err
    assert json.loads(out)["opt"] is None


def test_declared_calls_earn_the_library_handle(tmp_path):
    """The `calls:` line is what folded the utils' secrets and net into this jail, so it is
    also what earns `gu`: the child gets GLOBAL_UTILS_HOME pointed at THIS library and the
    library root on PATH, exactly as a util's own sibling calls resolve.
    """
    home = _lib(tmp_path, [("mailer", None, None, "none")])
    d = _routine(tmp_path)
    (d / "scripts" / "caller.py").write_text(CALLER, encoding="utf-8")
    code, out, err = scripts.run_script(
        d, "caller", [], policy=sandbox.SandboxPolicy(mode="off"),
        libraries_home=home, env_secrets={"MAIL_KEY": "m-1"})
    assert code == 0, err
    data = json.loads(out)
    assert data["gu_home"] == str(home)
    assert data["dispatched"] == "dispatched mailer"   # `gu` resolved off PATH
    assert data["mail_key"] == "m-1"        # inherited from the declared util


def test_script_deps_parses_pep723(tmp_path):
    d = _routine(tmp_path)
    assert scriptenv.script_deps(d, "probe") == []
    withdeps = SCRIPT.replace("# dependencies = []",
                              '# dependencies = ["requests>=2", "lxml"]')
    (d / "scripts" / "fetcher.py").write_text(withdeps, encoding="utf-8")
    assert scriptenv.script_deps(d, "fetcher") == ["requests>=2", "lxml"]


def test_missing_script_names_the_available_ones(tmp_path):
    d = _routine(tmp_path)
    code, _out, err = scripts.run_script(
        d, "nope", [], policy=sandbox.SandboxPolicy(mode="off"),
        libraries_home=tmp_path / "lib")
    assert code == 2 and "probe" in err


def test_snake_case_script_name_is_reachable(tmp_path):
    """A script a run wrote as scripts/gen_random_strings.py must be callable: the miss message
    lists its stem as available."""
    d = _routine(tmp_path)
    (d / "scripts" / "gen_random_strings.py").write_text(
        SCRIPT.replace("probe —", "gen_random_strings —"), encoding="utf-8")
    assert scripts.exists(d, "gen_random_strings")
    code, out, err = scripts.run_script(
        d, "gen_random_strings", ["x"], policy=sandbox.SandboxPolicy(mode="off"),
        libraries_home=tmp_path / "lib", env_secrets={})
    assert code == 0, err
    assert json.loads(out)["args"] == ["x"]
    # traversal-shaped or cased names stay invalid regardless of what is on disk
    assert not scripts.exists(d, "../evil")
    assert not scripts.exists(d, "Probe")
    assert not scripts.exists(d, "a.b")


def test_script_kind_is_base_and_validated():
    """Every routine may run its own scripts: their blast radius is the routine's own jail,
    the same as a util's, so a switch nobody turned off was ceremony."""
    assert "script" not in GATED_KINDS
    assert GrantPolicy().allows_kind("script")
    assert validate_action({"say": "s", "kind": "script", "name": "probe"}) == []
    assert validate_action({"say": "s", "kind": "script"})  # name required


def test_script_action_end_to_end(make_routine, scripted, monkeypatch):
    """The engine path: run_script gets the routine dir, args, and an env filtered to the
    script's DECLARED names — granted in, undecided/denied/undeclared absent — and the
    observation carries the script kind + output."""
    d = make_routine(slug="scriptr")
    cfg = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    cfg["grants"] = {"secret:PROC_TOKEN": True, "secret:OPT_TOKEN": False,
                     "secret:GRANTED_UNDECLARED": True}
    (d / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    (d / "scripts").mkdir()
    (d / "scripts" / "probe.py").write_text(SCRIPT, encoding="utf-8")
    monkeypatch.setattr("rsched.secrets.store.load_secrets",
                        lambda: {"PROC_TOKEN": "g-1", "OPT_TOKEN": "d-1",
                                 "GRANTED_UNDECLARED": "u-1"})
    calls = []
    monkeypatch.setattr("rsched.execution.scripts.run_script",
                        lambda rd, name, args, **kw:
                        (calls.append((rd, name, list(args), kw.get("env_secrets")))
                         or (0, "ran", "")))
    scripted([{"say": "poll deterministically", "kind": "script", "name": "probe",
               "args": ["--json"]}, finish()])
    server = ServerConfig()
    server.routines_home = d.parent
    server.libraries_home = d.parent.parent / "test-library"
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    events = read_events(run_dir / "transcript.jsonl")[0]
    obs = next(e for e in events if e["type"] == "observation"
               and e["payload"].get("kind") == "script")
    assert obs["payload"]["exit"] == 0 and obs["payload"]["stdout"] == "ran"
    rd, name, args, env_secrets = calls[0]
    assert (rd, name, args) == (d, "probe", ["--json"])
    assert env_secrets.get("PROC_TOKEN") == "g-1"           # declared + granted → in
    assert "OPT_TOKEN" not in env_secrets                   # declared + denied → absent
    assert "GRANTED_UNDECLARED" not in env_secrets          # granted but UNDECLARED → absent
    # …and the run is TOLD, as for a util (F290): the withheld optional secret is a count,
    # because it was declined (R17)
    assert obs["payload"]["withheld_optional"] == {"undecided": [], "denied": 1}


def test_script_inherits_its_callees_private_stores(tmp_path, monkeypatch):
    """A script's jail leaves out every util's private store, so the stores of the utils the script
    declares it calls are admitted by name; a `gu` call inside it needs them as a direct call does
    (F465)."""
    home = _lib(tmp_path)
    d = home / "utils" / "mailer"
    d.mkdir(parents=True)
    (d / "main.py").write_text(STORE_UTIL, encoding="utf-8")
    rd = _routine(tmp_path)
    (rd / "scripts" / "caller.py").write_text(CALLER, encoding="utf-8")
    assert scripts.callee_fs_paths(rd, "caller", home) == (("rw", "$MAIL_STORE"),)
    assert scripts.callee_fs_paths(rd, "probe", home) == ()      # declares no calls

    seen: list[dict] = []
    real_wrap = sandbox.wrap

    def capture(cmd, **kw):
        seen.append(kw)
        return real_wrap(cmd, **kw)

    monkeypatch.setattr(sandbox, "wrap", capture)
    monkeypatch.setattr(scriptenv, "interpreter", lambda _d, _n: Path(sys.executable))
    policy = sandbox.SandboxPolicy(mode="off", read_roots=(), write_roots=(), own_dir=rd)
    scripts.run_script(rd, "caller", [], policy=policy, libraries_home=home, timeout=30)
    assert seen and seen[-1]["fs_paths"] == (("rw", "$MAIL_STORE"),)
    assert seen[-1]["fs_roots"] is True                          # the wholesale mount stays


@pytest.mark.parametrize(("declares", "grants", "length"), [
    (VAR, {}, len(VALUE)),
    ("(none)", {}, 0),
    (VAR, {f"secret:{VAR}": False}, 0)])
def test_only_a_declaration_brings_a_script_the_daemons_credential(
        make_routine, scripted, monkeypatch, declares, grants, length):
    monkeypatch.setenv(VAR, VALUE)
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    d = make_routine(slug="daemonenv")
    atomic_write_yaml(d / "routine.yaml", {**routine_yaml(d), "grants": grants})
    (d / "scripts").mkdir(exist_ok=True)
    (d / "scripts" / "probe.py").write_text(
        f'"""probe — fixture.\n\nusage: probe\nnet: none\nsecrets: {declares}\n"""{PROBE}',
        encoding="utf-8")
    (d / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    (d / ".venv" / "bin" / "python").symlink_to(sys.executable)
    scripted([{"say": "run it", "kind": "script", "name": "probe", "args": []}, finish()])
    _status, run_dir = run_routine(d, server_for(d), run_ts="20260708-070000")
    obs = next(e["payload"] for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get("kind") == "script")
    assert f"length {length}\n" in obs["stdout"], obs
    assert VALUE not in obs["stdout"]        # what was injected is redacted from the capture
