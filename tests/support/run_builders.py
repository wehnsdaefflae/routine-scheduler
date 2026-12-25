"""On-disk and daemon doubles: the runner double the scheduler tests fire into, a git call with
a pinned identity, run-dir factories, and a thread hammer for concurrency regressions.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path


class FakeRunner:
    """Runner double: records fire/resume, marks the run active (keyed (home, slug) as the real
    one is — D247 — and firing into `routines`), returns the run id. active_states satisfies the
    scheduler's restart check as a no-op (orphans: `runner_reap.recover_orphans(runner, …)`)."""

    def __init__(self, *, ts: str = "20260717-120000"):
        self.fired: list[tuple[str, str]] = []
        self.briefs: list[str] = []
        self.resumed: list[tuple[str, str, str]] = []
        self.active: dict[tuple[str, str], str] = {}
        self.draining = False
        self.ts = ts

    def is_active(self, home: str, slug: str) -> bool:
        return (home, slug) in self.active

    def active_states(self):
        return []

    def active_view(self):
        return {"active_runs": {f"{h}/{s}": r for (h, s), r in self.active.items()},
                "active_run_states": {f"{h}/{s}": "running" for (h, s) in self.active}}

    async def fire(self, cfg, *, reason="schedule", brief="") -> str:
        self.fired.append((cfg.slug, reason))
        self.briefs.append(brief)
        self.active["routines", cfg.slug] = self.ts
        return f"{cfg.slug}:{self.ts}"

    async def resume(self, cfg, ts, *, reason="resume") -> str | None:
        self.resumed.append((cfg.slug, ts, reason))
        self.active["routines", cfg.slug] = ts
        return f"{cfg.slug}:{ts}"


def git_in(d, *args, date: str = "", check: bool = True):
    """Run git in `d` with a pinned test identity (and optionally pinned dates) — the one
    subprocess-git helper for the suite. Returns the CompletedProcess (use .stdout for
    output asserts, check=False to probe outcomes)."""
    import subprocess

    env = dict(os.environ)
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t",
                           *args], capture_output=True, text=True, timeout=30,
                          check=check, env=env)


def mk_run(routine_dir: Path, ts: str, state: str, *, turn: int = 3, pid: int | None = None,
           usage: dict | None = None, elapsed_s: float | None = None, question=None,
           summary: str | None = None, outcome: str | None = None, model: str | None = None,
           started: str | None = None, updated: str | None = None,
           transcript: list[dict] | None = None) -> Path:
    """One run-dir factory: runs/<ts>/status.json plus optional result.md / transcript
    lines. Callers pass only the fields their assertions need."""
    from rsched.core.paths import atomic_write_json

    run_dir = routine_dir / "runs" / ts
    run_dir.mkdir(parents=True, exist_ok=True)
    st: dict = {"run_id": f"{routine_dir.name}:{ts}", "state": state, "turn": turn}
    if pid is not None:
        st["pid"] = pid
    if usage is not None:
        st["usage"] = usage
    if elapsed_s is not None:
        st["elapsed_s"] = elapsed_s
    if question is not None:
        st["question"] = question
    if outcome is not None:
        st["outcome"] = outcome
    if model is not None:
        st["model"] = model
    if started is not None:
        st["started"] = started
    if updated is not None:
        st["updated"] = updated
    atomic_write_json(run_dir / "status.json", st)
    if summary:
        (run_dir / "result.md").write_text(summary, encoding="utf-8")
    if transcript is not None:
        (run_dir / "transcript.jsonl").write_text(
            "".join(json.dumps(e) + "\n" for e in transcript), encoding="utf-8")
    return run_dir


def usage_run(routine_dir: Path, ts: str, state: str, *, tin: int = 0, tout: int = 0,
              cost: float | None = None, elapsed_s: float = 0, model: str | None = None,
              cached: int = 0, cache_write: int = 0) -> Path:
    """mk_run with the token usage a stats reader folds: input and output always, the cost
    and both cache halves only when given."""
    usage = {"in": tin, "out": tout, **({"cost": cost} if cost is not None else {}),
             **({"cached_in": cached} if cached else {}),
             **({"cache_write": cache_write} if cache_write else {})}
    return mk_run(routine_dir, ts, state, usage=usage, elapsed_s=elapsed_s, model=model or None)


def hammer(work, threads: int = 6) -> list[BaseException]:
    """Run `work(tag)` on `threads` threads at once, switching between them as often as the
    interpreter allows, and return whatever any of them raised — the shape of a sync FastAPI
    handler's state under concurrent requests (they run on worker threads)."""
    errors: list[BaseException] = []

    def run(tag: int) -> None:
        try:
            work(tag)
        except Exception as exc:   # any failure kind is the regression
            errors.append(exc)

    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        pool = [threading.Thread(target=run, args=(n,)) for n in range(threads)]
        for t in pool:
            t.start()
        for t in pool:
            t.join()
    finally:
        sys.setswitchinterval(interval)
    return errors
