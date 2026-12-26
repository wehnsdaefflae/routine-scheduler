"""How a routine's script reaches `rsched.api`: the `uses:` line, what the jail adds for it and
nothing more, and the finding about a script that goes past it. The runs here are real processes
in the real jail."""

from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

from helpers import server_for
from jail_builders import needs_landlock
from rsched.engine.loop.runtime import run_routine
from rsched.execution import scriptapi, scriptenv, scripts
from rsched.runs.transcript import read_events
from rsched.sandbox import sandbox
from scripted_endpoint import finish

TS = "20260708-070000"
HEADER = '"""probe — asks the scheduler something.\n\nnet: none\n{uses}"""\n'
USES = "uses: rsched-api\n"
ASK = ("import json\nfrom rsched.api import DEFAULT_RULES, classify_action\n"
       "print(json.dumps([DEFAULT_RULES[0], classify_action({'kind': 'goal'}, None, '/r')]))\n")


def _write(routine: Path, body: str, uses: str = USES, block: str = "") -> None:
    (routine / "scripts").mkdir(parents=True, exist_ok=True)
    (routine / "scripts" / "probe.py").write_text(
        block + HEADER.format(uses=uses) + body, encoding="utf-8")


def _run(routine: Path, **policy) -> tuple[int, str, str]:
    lib = routine.parent.parent / "lib"
    lib.mkdir(exist_ok=True)
    return scripts.run_script(
        routine, "probe", [], libraries_home=lib,
        policy=sandbox.SandboxPolicy(mode="strict", own_dir=routine, **policy))


@pytest.fixture
def routine(tmp_path):
    d = tmp_path / "routines" / "r"
    d.mkdir(parents=True)
    return d


@pytest.fixture
def closed_tmp(monkeypatch):
    """The jail without its scratch folders: pytest's tmp_path lies in one, and these tests ask
    what a script may NOT reach."""
    toolchain = sandbox.toolchain
    scratch = {"/tmp", "/var/tmp", tempfile.gettempdir()}  # noqa: S108 — named to be taken away
    monkeypatch.setattr(sandbox, "toolchain", lambda: (
        toolchain()[0], [p for p in toolchain()[1] if p not in scratch]))


@pytest.mark.slow     # waits for a scripted run and its jailed script
@needs_landlock
def test_a_run_executes_a_script_that_uses_the_api(make_routine, scripted):
    d = make_routine(slug="apir")
    _write(d, ASK)
    scripted([{"say": "ask", "kind": "script", "name": "probe"}, finish()])
    status, run_dir = run_routine(d, server_for(d, sandbox="strict"), run_ts=TS)
    assert status == "ok"
    obs = next(e["payload"] for e in read_events(run_dir / "transcript.jsonl")[0]
               if e["type"] == "observation" and e["payload"].get("kind") == "script")
    assert obs["exit"] == 0, obs
    assert json.loads(obs["stdout"]) == ["evidence-discipline", "process"]


@needs_landlock
def test_an_undeclared_import_fails_and_says_which_line_is_missing(routine):
    _write(routine, ASK, uses="")
    code, _out, err = _run(routine)
    assert code != 0
    assert "uses: rsched-api" in err


@pytest.mark.slow     # waits for jailed scripts, one with a venv of its own
@needs_landlock
@pytest.mark.usefixtures("closed_tmp")
def test_the_declaration_adds_the_package_and_nothing_else(routine):
    """The one new path is the scheduler's own code, read-only."""
    other = routine.parent / "other"
    other.mkdir()
    (other / "routine.yaml").write_text("slug: other\n", encoding="utf-8")
    package = sandbox.engine_package()
    checkout = package.parents[1]
    _write(routine, (
        "import json, pathlib\nfrom rsched import api\n"
        f"cfg, problems = api.load_routine(pathlib.Path({str(other)!r}))\n"
        "def blocked(act):\n"
        "    try:\n        act()\n    except PermissionError:\n        return True\n"
        "    return False\n"
        "print(json.dumps([cfg is None, problems,\n"
        f"    blocked(lambda: open({str(package / 'planted.py')!r}, 'w')),\n"
        f"    blocked(lambda: open({str(checkout / 'pyproject.toml')!r}).read())]))\n"))
    code, out, err = _run(routine)
    assert code == 0, err
    unreadable, problems, no_write, no_checkout = json.loads(out)
    assert unreadable and "Permission denied" in problems[0]
    assert no_write and no_checkout
    assert not (package / "planted.py").exists()
    assert _run(routine, read_roots=(other,))[1].startswith("[false")


@pytest.mark.parametrize(("uses", "blocked"), [(USES, False), ("", True)])
def test_a_failed_script_is_told_the_package_is_outside_only_when_it_is(make_routine, scripted,
                                                                        uses, blocked):
    """A traceback through the package names files its jail holds — or does not, undeclared."""
    d = make_routine(slug="apir")
    named = sandbox.engine_package() / "api" / "config.py"
    _write(d, f"import sys\nsys.exit('failed at {named}')\n", uses=uses)
    scripted([{"say": "ask", "kind": "script", "name": "probe"}, finish()])
    _status, run_dir = run_routine(d, server_for(d, sandbox="permissive"), run_ts=TS)
    obs = next(e["payload"] for e in read_events(run_dir / "transcript.jsonl")[0]
               if e["type"] == "observation" and e["payload"].get("kind") == "script")
    assert obs["exit"] == 1
    assert (obs.get("blocked_paths", {}).get("paths") == [str(named)]) is blocked


@pytest.mark.slow     # waits for a jailed script
@needs_landlock
@pytest.mark.usefixtures("closed_tmp")
def test_the_writer_writes_where_the_jail_lets_it(routine):
    """Its own `state/` takes the contract; a routine the run holds no write root over, and a
    directory the jail seals in its own, refuse it."""
    (routine / "state").mkdir()
    (routine / "runs").mkdir()
    other = routine.parent / "other"
    (other / "state").mkdir(parents=True)
    _write(routine, (
        "import json, sys\nfrom rsched.api import write_contract\n"
        "def write(where):\n"
        "    try:\n"
        "        write_contract(where, change='c', component='recipe', targets=['signal:unmet'],\n"
        "                       direction='down', runs=3, rollback='abc')\n"
        "    except OSError as exc:\n        return type(exc).__name__\n"
        "    return 'written'\n"
        f"print(json.dumps([write('.'), write({str(other)!r}), write('runs')]))\n"))
    code, out, err = _run(routine, read_roots=(other,))
    assert code == 0, err
    assert json.loads(out) == ["written", "PermissionError", "PermissionError"]
    assert json.loads((routine / "state" / "changes.jsonl").read_text())["change"] == "c"
    assert not (other / "state" / "changes.jsonl").exists()


def _wheel(folder: Path, name: str, version: str) -> str:
    """A one-module wheel on disk, as a PEP 508 requirement: installs with no network."""
    path = folder / f"{name}-{version}-py3-none-any.whl"
    info = f"{name}-{version}.dist-info"
    with zipfile.ZipFile(path, "w") as wheel:
        wheel.writestr(f"{name}.py", f"VERSION = {version!r}\n")
        wheel.writestr(f"{info}/METADATA",
                       f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        wheel.writestr(f"{info}/WHEEL",
                       "Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        wheel.writestr(f"{info}/RECORD", "")
    return f"{name} @ {path.as_uri()}"


@pytest.mark.slow     # waits for a venv built by uv
@needs_landlock
def test_a_script_with_dependencies_of_its_own_uses_the_api_too(routine, tmp_path):
    needed = _wheel(tmp_path, "tinydep", "1.0")
    _write(routine, "import tinydep\nprint(tinydep.VERSION)\n" + ASK,
           block=f'# /// script\n# dependencies = ["{needed}"]\n# ///\n')
    code, out, err = _run(routine)
    assert code == 0, err
    version, answer = out.splitlines()
    assert (version, json.loads(answer)[1]) == ("1.0", "process")
    assert scriptenv.interpreter(routine, "probe") == (
        routine / "scripts" / ".venv-api" / "bin" / "python")
    assert "scripts/.venv-api/" in (routine / ".gitignore").read_text(encoding="utf-8")
    assert scriptenv._api_venv_steps(routine / "scripts" / ".venv-api") == []


@pytest.mark.slow     # waits for a venv build by uv
@needs_landlock
def test_a_dependency_at_odds_with_the_engine_is_refused_at_the_build(routine, tmp_path):
    needed = _wheel(tmp_path, "pydantic", "0.0.1")
    _write(routine, ASK, block=f'# /// script\n# dependencies = ["{needed}"]\n# ///\n')
    code, _out, err = _run(routine)
    assert code == 2
    assert "venv setup failed" in err and "pydantic" in err


# ---- what a script's source says ------------------------------------------------------------


def _findings(body: str, uses: str = "") -> str:
    return "; ".join(scriptapi.findings(HEADER.format(uses=uses) + body))


@pytest.mark.parametrize(("body", "said"), [
    ("from rsched.config.base import DEFAULT_RULES", "offers DEFAULT_RULES"),
    ("from rsched import changecontracts as cc\ncc.write_contract('.')", "offers write_contract"),
    ("import rsched.engine.overhead as o\no.classify({}, None, '')", "offers classify_action"),
    ("from rsched.endpoints import EndpointRegistry", "offers resolve_role"),
    ("import importlib\nimportlib.import_module('rsched.web.app')", "for rsched.web.app"),
    ("from rsched.web.app import create_app", "for rsched.web.app.create_app"),
    ("import subprocess\nsubprocess.run(['python3', '-c', 'from rsched.config import base'])",
     "another interpreter"),
    ("SNIPPET = 'import sys; import rsched.config.base as b'", "another interpreter"),
    ("PY = '/opt/rsched-venv/bin/python3'", "environment by path"),
    (f"PY = {sys.executable!r}", "environment by path"),
    ("import sys\nsys.path.insert(0, '/src/x')\nfrom rsched import api", "`sys.path`"),
    ("import sys\nsys.path[:0] = ['/src/x']\nfrom rsched import api", "`sys.path`"),
    ("import sys\nsys.path += ['/src/x']\nfrom rsched import api", "`sys.path`"),
    ("from rsched.api import DEFAULT_RULES", "without declaring it"),
    ("import rsched\nrsched.api.DEFAULT_RULES", "without declaring it"),
])
def test_a_script_that_goes_past_the_api_is_named(body, said):
    assert said in _findings(body)


@pytest.mark.parametrize(("body", "uses"), [
    ("import json", ""),
    ("from rsched.api import DEFAULT_RULES", USES),
    ("from rsched import api\napi.load_routine('.')", USES),
    (("import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent))\n"
     "from rsched.api import TASK"), USES),
    ("import sys\nsys.path.insert(0, '/src')\nfrom rsched.web.app import create_app",
     "uses: scheduler-source\n"),
    ("def f():\n    '''Never import rsched here, nor /opt/rsched-venv.'''", ""),
    ("print('3 messages from rsched runs')", ""),
    ("SNIPPET = 'from rsched.api import TASK'", ""),
    ("this does not parse", ""),
])
def test_a_script_that_does_not_is_left_alone(body, uses):
    assert _findings(body, uses) == ""


def test_a_word_that_means_nothing_is_said():
    assert "rsched_api" in _findings("", "uses: rsched_api\n")


def test_the_declaration_inside_the_dependency_block_is_caught(routine):
    _write(routine, "", uses="", block='# /// script\n# uses = ["rsched-api"]\n# ///\n')
    assert scripts.misdeclared(routine, "probe") == ["uses"]
