"""One workflow pattern (`workflows/<slug>.py`), read statically: its META, its entry point,
its action imports, its `CHECKS` and the contract it hands every routine built from it.

A pattern's prose becomes a routine's recipe, so what a recipe may not say is refused here
first (`taskcontract`, `toolnames`).
"""

from __future__ import annotations

from pathlib import PurePosixPath

from rsched.core.ids import is_slug
from rsched.library.pyworkflow import REQUIRED_META, parse_py
from rsched.library.taskcontract import pattern_problems

from .documents import tag_problems
from .toolnames import tool_names

#: The stage exit checks a pattern may declare in `CHECKS`, each with the keys it takes. A
#: `script` check is left out: it names a routine's own script, and a routine has none at birth.
CHECK_KEYS = {"written_this_run": {"path", "check", "binding"},
              "state": {"path", "check", "key", "equals", "binding"}}


def lint_workflow_py(source: str, *, filename: str, rule_slugs: list[str]) -> list[str]:
    """Every problem of one pattern file; `rule_slugs` are the rules its `includes` may name."""
    try:
        meta = parse_py(source)
    except SyntaxError as exc:
        return [f"{filename}: invalid Python ({exc.msg} at line {exc.lineno})"]
    except ValueError as exc:
        return [f"{filename}: {exc}"]
    problems: list[str] = [f"{filename}: META missing {key!r}"
                           for key in REQUIRED_META
                           if key not in meta or meta[key] in (None, "")]
    slug = str(meta.get("slug", ""))
    if slug and not is_slug(slug):
        problems.append(f"{filename}: slug {slug!r} is not kebab-case")
    if slug and filename != f"{slug}.py":
        problems.append(f"{filename}: filename does not match slug {slug!r}")
    problems += tag_problems(meta, filename)
    problems.extend(f"{filename}: include {rule!r} does not resolve to rules/{rule}.md"
                    for rule in meta.get("includes") or [] if rule not in rule_slugs)
    if not meta.get("has_main"):
        problems.append(f"{filename}: no top-level main() function (the per-run control flow)")
    if not meta.get("phases"):
        problems.append(f"{filename}: missing PHASES (the cross-run progression)")
    problems += pattern_problems(source, meta, filename)
    problems += check_problems(meta.get("checks"), filename)
    problems += _tools_problems(meta, filename)
    problems += tool_names(source, filename=filename, subject="library prose")
    return problems


def _tools_problems(meta: dict, filename: str) -> list[str]:
    """The `tools:` allowlist against the pattern's own action-import line. The engine narrows
    the schema to the allowlist, so an imported kind it excludes describes a channel the run
    cannot emit.
    """
    # deferred: the action vocabulary sits in the engine, which imports this package
    from rsched.engine.actions.actions import ALWAYS_KINDS, KINDS

    tools = meta.get("tools")
    if tools is None:
        return []
    if not isinstance(tools, list):
        return [f"{filename}: tools must be a list of action kinds"]
    problems: list[str] = []
    if unknown := [t for t in tools if t not in KINDS]:
        problems.append(f"{filename}: tools names unknown action kind(s) "
                        f"{unknown} — the vocabulary is engine/actions/actionschema.KINDS")
    if stray := [n for n in meta.get("action_imports") or []
                 if n in KINDS and n not in tools and n not in ALWAYS_KINDS]:
        problems.append(f"{filename}: imports action kind(s) {stray} that tools: excludes — "
                        "the schema is narrowed to tools, so the pattern would describe "
                        "channels the run cannot emit. Trim the import or widen tools")
    return problems


def check_problems(checks: object, filename: str) -> list[str]:
    """Why this `CHECKS` literal could not be carried into a routine, one line per defect.

    `CHECKS` lists the stage exit checks (`engine/finish/exitchecks.py`) a routine built from
    the pattern is born with, e.g. `{"path": "state/gate.json", "check": "written_this_run"}`;
    `authoring/decompose.py` places each on the stage that produces its path.
    """
    if checks is None:
        return []
    if not isinstance(checks, list):
        return [f"{filename}: CHECKS must be a list of check mappings"]
    out: list[str] = []
    for i, check in enumerate(checks, 1):
        where = f"{filename}: CHECKS[{i}]"
        if not isinstance(check, dict):
            out.append(f"{where} is not a mapping")
            continue
        kind = check.get("check")
        if not isinstance(kind, str) or kind not in CHECK_KEYS:   # a literal may be unhashable
            out.append(f"{where}: check {kind!r} is not one of {', '.join(CHECK_KEYS)}")
            continue
        if stray := sorted(set(check) - CHECK_KEYS[kind]):
            out.append(f"{where}: a {kind} check has no {', '.join(stray)}")
        path = check.get("path")
        if not isinstance(path, str) or not _inside_the_routine(path):
            out.append(f"{where}: path must be a relative path inside the routine "
                       f"(got {path!r})")
        if kind == "state" and not str(check.get("key") or "").strip():
            out.append(f"{where}: a state check names the `key` it reads")
        if "binding" in check and not isinstance(check["binding"], bool):
            out.append(f"{where}: binding is true or false")
    return out


def _inside_the_routine(path: str) -> bool:
    p = PurePosixPath(path)
    return bool(path.strip()) and not p.is_absolute() and ".." not in p.parts
