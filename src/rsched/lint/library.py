"""The whole library's verdict: every document of every kind, by its path in the library.

`lint_all` is what `rsched lint` and the console report, so a kind it does not walk is a kind
nobody checks. The files it reads are fingerprinted by `reads._sources`; a kind
added here joins that list.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from rsched.library import docs, playbooks
from rsched.library import patterns as pattern_files
from rsched.library.repo import permissions_dir, rules_dir, workflows_dir
from rsched.reminders import curated
from rsched.settings import patterns

from .documents import (
    lint_global_reminder,
    lint_permission_text,
    lint_playbook_text,
    lint_rule_text,
)
from .workflows import lint_workflow_py


def lint_all(home: Path) -> dict[str, list[str]]:
    """Path within the library repo `home` → its problems; an empty list means clean."""
    rules = docs.slugs(rules_dir(home))
    results: dict[str, list[str]] = {}
    for path in _files(workflows_dir(home), "*.py"):
        results[f"workflows/{path.name}"] = lint_workflow_py(
            path.read_text(encoding="utf-8"), filename=path.name, rule_slugs=rules)
    for kind, directory, pattern, linter in (
            ("rules", rules_dir(home), "*.md", lint_rule_text),
            ("permissions", permissions_dir(home), "*.md", lint_permission_text),
            ("reminders", curated.reminders_home(home), "*.json", lint_global_reminder)):
        for path in _files(directory, pattern):
            results[f"{kind}/{path.name}"] = linter(path.read_text(encoding="utf-8"),
                                                    filename=path.name)
    results.update(lint_patterns(home, rules, docs.slugs(permissions_dir(home))))
    for path in _files(playbooks.playbooks_dir(home), f"*/{playbooks.MAIN}"):
        name = f"{path.parent.name}/{path.name}"
        results[f"playbooks/{name}"] = lint_playbook_text(path.read_text(encoding="utf-8"),
                                                          filename=name)
    return results


def _files(directory: Path, pattern: str) -> Iterable[Path]:
    return sorted(directory.glob(pattern)) if directory.is_dir() else []


def lint_patterns(home: Path, rules: list[str], permissions: list[str]) -> dict[str, list[str]]:
    """Every settings pattern (`patterns/*.yaml`): sound as a document, and naming only rules,
    permissions and a workflow the library holds — a routine following it would otherwise be
    bound to nothing. A file that is no pattern at all is reported too: every other reader
    passes it over.
    """
    workflows = {p.stem for p in _files(workflows_dir(home), "*.py")}
    out: dict[str, list[str]] = {f"patterns/{file}": [f"patterns/{file}: {why}"]
                                 for file, why in pattern_files.unusable(home).items()}
    for p in patterns.list_all(home):
        name = f"patterns/{p['slug']}.yaml"
        settings = p["settings"]
        found = [*p["problems"],
                 *(f"rule {r!r} is not in the library" for r in settings.get("rules") or []
                   if r not in rules),
                 *(f"permission {d!r} is not in the library"
                   for d in settings.get("permissions") or [] if d not in permissions)]
        if p["workflow"] not in workflows:
            found.append(f"workflow {p['workflow']!r} is not in the library")
        out[name] = [f"{name}: {f}" for f in found]
    return out
