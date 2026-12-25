"""The scheduler's own source repository: the remote its code is pushed to, and the probe that
says whether a git remote is reachable. Setting a remote never removes `origin`: this is the
live code repo.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel

from rsched.config.store import update_config
from rsched.git import libgit

router = APIRouter()


class RemoteBody(BaseModel):
    remote: str


def _origin_of(home: Path) -> str:
    """The repo's `origin` URL, or "" when it has none."""
    r = libgit.git(home, "remote", "get-url", "origin")
    return r.stdout.strip() if r.returncode == 0 else ""


@router.get("/settings/source")
def get_source_repo(request: Request) -> dict:
    server = request.app.state.server
    home = server.source_repo
    is_git = (home / ".git").is_dir()
    branch = ""
    if is_git:
        r = libgit.git(home, "rev-parse", "--abbrev-ref", "HEAD")
        branch = r.stdout.strip() if r.returncode == 0 else ""
    return {"home": str(home), "remote": _origin_of(home) or server.source_remote,
            "exists": is_git, "branch": branch or "main"}


@router.put("/settings/source")
def set_source_remote(request: Request, body: RemoteBody) -> dict:
    """Save the remote, point `origin` at it and push the current branch there."""
    server = request.app.state.server
    home = server.source_repo
    update_config(server, lambda raw: raw.update(source_remote=body.remote))
    server.source_remote = body.remote
    result: dict = {"ok": True, "pushed": False}
    if body.remote and (home / ".git").is_dir():
        # `--`: a URL starting with a dash is an address, never a git option
        set_url = libgit.git(home, "remote", "set-url", "--", "origin", body.remote)
        if set_url.returncode != 0:                     # no origin yet → add it
            libgit.git(home, "remote", "add", "--", "origin", body.remote)
        try:
            push = libgit.git(home, "push", "-u", "origin", "HEAD", timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {**result, "push_error": f"push did not finish: {exc}"[:200]}
        result["pushed"] = push.returncode == 0
        if push.returncode != 0:
            result["push_error"] = push.stderr.strip()[:200]
    return result


@router.post("/settings/test-remote")
def test_remote(body: RemoteBody) -> dict:
    """Whether a git remote is reachable AND authorized. Prompts are disabled, so a private repo
    without credentials fails with git's own error instead of hanging on a username.
    """
    url = body.remote.strip()
    if not url:
        return {"ok": False, "error": "no remote URL configured"}
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    try:
        # `--`: a URL starting with a dash is an address, never a git option
        r = subprocess.run(["git", "ls-remote", "--heads", "--", url],
                           capture_output=True, text=True, timeout=30, env=env, check=False)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timed out after 30s — host unreachable?"}
    if r.returncode == 0:
        branches = [ln.split("refs/heads/")[-1] for ln in r.stdout.splitlines() if ln.strip()]
        detail = (f"reachable — {len(branches)} branch(es)"
                  + (f": {branches[0]}…" if branches else ""))
        return {"ok": True, "branches": len(branches), "detail": detail}
    raw = r.stderr.strip() or "git ls-remote failed"
    last = raw.splitlines()[-1][:300]
    low = raw.lower()
    # the two errors a first setup meets, each with what to do about it
    if any(s in low for s in ("could not read username", "authentication failed",
                              "terminal prompts disabled")):
        return {"ok": False, "error": "authentication required — is it a private repo? run "
                "`gh auth login` in the container (see deploy/SETUP.md)", "detail": last}
    if "not found" in low:
        return {"ok": False, "detail": last,
                "error": "repository not found (or no access) — check the URL and auth"}
    return {"ok": False, "error": last}
