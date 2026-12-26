"""The merge tool (`deploy/merge-to-main.py`) as a test drives it: loaded by path, and the
throwaway repositories a merge runs in — a `main` pushed to a local origin, a candidate worktree
beside it, and the gate stamp that covers the candidate."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

from gate_builders import git

MERGE = Path(__file__).resolve().parents[2] / "deploy" / "merge-to-main.py"
#: What the throwaway repository holds as its gate script, which a stamp must name by hash.
GATE_SCRIPT = "# the gate this repository ships\n"


def _load():
    """The script by path — and REGISTERED, because `@dataclass` resolves its module's globals
    through `sys.modules` while the class is being made."""
    spec = importlib.util.spec_from_file_location("merge_to_main", MERGE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


merge_to_main = _load()


def changelog(*versions: str, top_date: str = "2026-11-22") -> str:
    """A CHANGELOG of these releases, newest first."""
    dates = [top_date, *["2026-11-22"] * len(versions)]
    body = "\n\n".join(f"## [{v}] — {day}\n\n### Fixed\n- something"
                       for v, day in zip(versions, dates, strict=False))
    return f"# Changelog\n\n{body}\n"


def own_release(version: str, **dated) -> dict[str, str]:
    """The two files of a candidate's own release: its CHANGELOG entry on top of the releases
    main shipped, and the version it declares."""
    return {"CHANGELOG.md": changelog(version, "0.587.0", "0.586.0", **dated),
            "src/rsched/__init__.py": f'__version__ = "{version}"\n'}


def commit(cwd: Path, files: dict[str, str], message: str) -> str:
    """Write `files` (path → text) in `cwd`, commit them, and return the new head."""
    for name, text in files.items():
        (cwd / name).parent.mkdir(parents=True, exist_ok=True)
        (cwd / name).write_text(text, encoding="utf-8")
    git(cwd, "add", "--", *files)
    git(cwd, "commit", "--quiet", "-m", message)
    return git(cwd, "rev-parse", "HEAD")


def _identity(repo: Path) -> None:
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")


def repo_with_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """A repository whose `main` shipped 0.587.0, and a worktree on `audit/cand` inside it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    _identity(repo)
    commit(repo, {"CHANGELOG.md": changelog("0.587.0", "0.586.0"),
                  "src/rsched/__init__.py": '__version__ = "0.587.0"\n',
                  "src/rsched/core.py": "x = 0\n",
                  "deploy/gate/candidate_gate.py": GATE_SCRIPT}, "main at 0.587.0")
    tree = repo / ".audit-wt" / "cand"
    git(repo, "worktree", "add", "--quiet", "-b", "audit/cand", str(tree))
    return repo, tree


def with_origin(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """The same, its `main` pushed to a local bare origin, and a merge lease of this test's own
    instead of the box's."""
    monkeypatch.setattr(merge_to_main, "LEASE", tmp_path / "merge.lock")
    repo, tree = repo_with_worktree(tmp_path)
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--quiet", "--bare", "--initial-branch=main", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "--quiet", "origin", "main")
    return repo, tree


def pushed_from_elsewhere(tmp_path: Path) -> None:
    """Move the origin's `main` from a second clone, so the local one is behind it."""
    other = tmp_path / "elsewhere"
    git(tmp_path, "clone", "--quiet", str(tmp_path / "origin.git"), str(other))
    _identity(other)
    commit(other, {"NOTES.md": "pushed from elsewhere\n"}, "origin moved")
    git(other, "push", "--quiet", "origin", "main")


def evidence(repo: Path, stamp: str, summary: dict | str) -> None:
    """The result file a gate left in `repo` (a string is written as it is)."""
    where = repo / ".audit-wt" / ".gate-evidence"
    where.mkdir(parents=True, exist_ok=True)
    text = summary if isinstance(summary, str) else json.dumps(summary)
    (where / f"{stamp}.result.json").write_text(text, encoding="utf-8")


def covering(repo: Path, **over) -> dict:
    """The summary the repository's own gate records for the candidate: green, clean, naming the
    branch head, the stages that ran and the script that judged it."""
    summary = {"verdict": "green", "mode": "release", "dirty": [],
               "commit": git(repo, "rev-parse", "audit/cand"),
               "stages_run": ["quality", "fast", "ui"],
               "gate_script": {"path": str(repo / "deploy/gate/candidate_gate.py"),
                               "sha256": hashlib.sha256(GATE_SCRIPT.encode()).hexdigest()}}
    return {**summary, **over}


def stamped(repo: Path, tree: Path, **over) -> None:
    """Record a green release stamp, `111`, covering the candidate's head."""
    evidence(repo, "111", covering(repo, root=str(tree), **over))


def landable(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """A stamped candidate with an origin to push to: a source change and ONE release of its own,
    numbered 0.590.0 so the merge has to move it."""
    repo, tree = with_origin(tmp_path, monkeypatch)
    commit(tree, {"src/rsched/feature.py": "x = 1\n", **own_release("0.590.0")}, "the candidate")
    stamped(repo, tree)
    return repo, tree


def candidate_to_rebase(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """The same with a note main gained under it, so the rebase has work to do."""
    repo, tree = landable(tmp_path, monkeypatch)
    commit(repo, {"NOTES.txt": "a note no test reads\n"}, "main gained a root note")
    git(repo, "push", "--quiet", "origin", "main")
    return repo, tree


def where(repo: Path, tree: Path) -> tuple[str, ...]:
    """Everything a put-back restores: both branches, what the tree has checked out, and that
    neither checkout holds a half-made change."""
    return (git(repo, "rev-parse", "main"), git(repo, "rev-parse", "audit/cand"),
            git(tree, "rev-parse", "--abbrev-ref", "HEAD"), git(tree, "status", "--porcelain"),
            git(repo, "status", "--porcelain", "--untracked-files=no"))


def shell_script(path: Path, body: str) -> None:
    """An executable `sh` script: a hook, or a stand-in on the PATH."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
