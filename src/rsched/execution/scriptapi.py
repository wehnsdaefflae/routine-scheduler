"""How a routine's script reaches the SCHEDULER'S own code: the `uses:` line of its header.

`uses: rsched-api` hands the script `rsched.api`, the one declared surface, of the engine that
runs it. `uses: scheduler-source` declares the opposite case — a script that develops the
scheduler and imports a source checkout on purpose — and hands it nothing; it only makes the
exception visible. `findings` reads a script's source and says where it reaches past the API; it
reports and never refuses.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import rsched
from rsched.utils.header import parse_header

#: The importable surface, and the header word that asks for it.
MODULE = "rsched.api"
API = "rsched-api"
#: The declared exemption: this script works ON the scheduler, so the API is not for it.
SOURCE = "scheduler-source"
WORDS = (API, SOURCE)
#: The version of the engine that started the script, exported so the API can say when the
#: scheduler was replaced underneath a live run.
ENGINE_VERSION_VAR = "RSCHED_ENGINE_VERSION"

_STARTER = Path(__file__).resolve().with_name("apistart.py")


def start(script: Path, env: dict[str, str]) -> list[str]:
    """What follows the interpreter to start a script that declares the API, its arguments left to
    the caller; `env` is told the engine's version. The one way in for every caller: an interpreter
    may have another `rsched` installed than the one running, and must not answer with it.
    """
    env[ENGINE_VERSION_VAR] = rsched.__version__
    return [str(_STARTER), str(script)]


#: What scripts import from the internals, by name, and what the API calls it. Keyed by the bare
#: NAME because the modules move; tests/api/test_api_surface.py holds every value to the API.
REPLACEMENTS = {
    "EVENTS": "HEALTH_EVENTS",
    "EndpointRegistry": "resolve_role",
    "KINDS": "ACTION_KINDS",
    "KIND_PROSE": "kind_prose",
    "SIGNALS": "SIGNALS",
    "cache_gap": "cache_gap",
    "classify": "classify_action",
    "effective_kinds": "allowed_actions",
    "effective_settings": "effective_settings",
    "fold_legs": "fold_legs",
    "judge": "judge_change",
    "kind_bullets": "kind_prose",
    "load_policy": "allowed_actions",
    "load_routine": "load_routine",
    "load_server_config": "load_server_config",
    "load_tuning": "load_tuning",
    "read_events": "run_events",
    "recorded_events": "run_events",
    "RoutineConfig": "RoutineConfig",
    "role_default_model": "role_default_model",
    "routine_health": "routine_health",
    "run_signals": "run_signals",
    "ServerConfig": "ServerConfig",
    "stream_events": "run_events",
    "usage_runs": "usage_runs",
    "write_contract": "write_contract",
}
#: Every default and vocabulary constant keeps its name in the API.
_CONSTANT = re.compile(r"(DEFAULT|MODEL|DECISION|ROUTINE_MODEL|EFFORT|DELIBERATION|LADDER|TUNING|"
                       r"ENDPOINT|NATIVE_MM|KEY_VAR|MIN_OVERSIGHT|UNCENSORED)_[A-Z_]+")

#: The engine image's environment, by the name scripts hardcode.
_ENGINE_VENV = "rsched-venv"
#: An import statement in a string, not the words "from rsched" in a message.
_SNIPPET = re.compile(r"(?m)(?:^|[;\s])(?:from\s+rsched\b(?!\.api\b)[\w.]*\s+import\b"
                      r"|import\s+rsched\b(?!\.api\b))")


def wants_api(header: dict) -> bool:
    """Does this parsed header ask for the API?"""
    return API in header["uses"]


def _imported(tree: ast.Module) -> tuple[set[str], bool]:
    """`(internal names, imports the API?)`: every dotted `rsched` name a script imports outside
    the API, with what it reads off an imported module (`base.DEFAULT_RULES`).
    """
    names: set[str] = set()
    bound: dict[str, str] = {}
    api = False
    for node in ast.walk(tree):
        found: list[tuple[str, str]] = []       # (dotted name, the name it is bound to)
        if isinstance(node, ast.Import):
            found = [(a.name, a.asname or a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found = [(f"{node.module}.{a.name}", a.asname or a.name) for a in node.names]
            if node.module == MODULE:
                api, found = True, []
        elif (isinstance(node, ast.Call) and node.args
              and getattr(node.func, "attr", getattr(node.func, "id", "")) == "import_module"
              and isinstance(node.args[0], ast.Constant)):
            found = [(str(node.args[0].value), "")]
        for dotted, name in found:
            if dotted == MODULE:
                api = True
            elif dotted.split(".")[0] == "rsched":
                names.add(dotted)
                bound[name] = dotted
    read: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and (base := bound.get(ast.unparse(node.value))):
            names.add(f"{base}.{node.attr}")
            read.add(base)
    return names - read - {MODULE}, api or MODULE in names


def _strings(tree: ast.Module) -> list[str]:
    """Every string constant that is not a docstring or a bare expression."""
    prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    return [node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and id(node) not in prose]


def _steers_the_import_path(tree: ast.Module) -> bool:
    """Does it put a folder other than its own on `sys.path`, by a call or an assignment?"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            steers = (node.func.attr in ("insert", "append", "extend")
                      and ast.unparse(node.func.value) == "sys.path")
        elif isinstance(node, ast.Assign | ast.AugAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            steers = any(ast.unparse(t).partition("[")[0] == "sys.path" for t in targets)
        else:
            continue
        if steers and "__file__" not in ast.unparse(node):
            return True
    return False


def _replacement(dotted: str) -> str:
    name = dotted.rpartition(".")[2]
    return name if _CONSTANT.fullmatch(name) else REPLACEMENTS.get(name, "")


def findings(source: str) -> list[str]:
    """What this script does about the scheduler's code that its header does not declare, one
    clause each, naming the way out; [] for a script that leaves the scheduler alone, uses the
    API as declared, or declares that it works on the scheduler's source.

    A file that does not parse is judged on its header alone: running it says the rest.
    """
    uses = parse_header(source)["uses"]
    unknown = [word for word in uses if word not in WORDS]
    found = [(f"its `uses:` line names {', '.join(unknown)}, which means nothing "
             f"(the words are {', '.join(WORDS)})")] if unknown else []
    if SOURCE in uses:
        return found
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return found
    internals, api = _imported(tree)
    if internals:
        offered = sorted({new for name in internals if (new := _replacement(name))})
        missing = sorted(name for name in internals if not _replacement(name))
        found.append(
            f"it imports scheduler internals ({', '.join(sorted(internals))}), which any release "
            "may move"
            + (f"; `{MODULE}` offers {', '.join(offered)}" if offered else "")
            + (f"; it has no counterpart by name for {', '.join(missing)} (docs/authoring.md says "
               "what a script does instead)" if missing else ""))
    strings = _strings(tree)
    if any(_SNIPPET.search(text) for text in strings):
        found.append("it hands another interpreter code that imports scheduler internals")
    if (internals or api) and _steers_the_import_path(tree):
        found.append("it puts a folder on `sys.path`, so the scheduler it imports is that "
                     "folder's and not the one running it")
    own_venv = sys.prefix if sys.prefix != sys.base_prefix else _ENGINE_VENV
    if any(_ENGINE_VENV in text or own_venv in text for text in strings):
        found.append("it names the engine's own environment by path")
    if api and API not in uses:
        found.append(f"it imports `{MODULE}` without declaring it, so the jail does not hand it "
                     "over")
    return found


def script_findings(routine_dir: Path) -> dict[str, list[str]]:
    """`{script name: findings}` for every script of a routine that has any."""
    out = {}
    for path in sorted((routine_dir / "scripts").glob("*.py")):
        try:
            found = findings(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        if found:
            out[path.stem] = found
    return out


#: The declaration to add, spelled once for every reader that offers it.
DECLARATION = f"uses: {API}"

_NO_PACKAGE = re.compile(r"No module named 'rsched(\.api)?'")


def missing_note(script: Path, code: int, err: str) -> str:
    """Why `rsched` did not import, for a script that failed on it without the declaration; ""
    otherwise.
    """
    if code == 0 or not _NO_PACKAGE.search(err or ""):
        return ""
    return (f"\n[engine] The docstring of {script} carries no `{DECLARATION}` line, which is what "
            f"hands a script the scheduler's `{MODULE}`. Add that header line and rerun; no other "
            "part of the scheduler is offered to a script.")
