"""A detached-task rig: a fake runner, a server, and the request, owner and task records the
detached path reads."""

from __future__ import annotations

import os

import yaml

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json
from rsched.daemon.runner import Runner
from run_builders import FakeRunner


def detached_server(tmp_path) -> ServerConfig:
    s = ServerConfig()
    s.routines_home = tmp_path / "routines"
    s.conversations_home = tmp_path / "conversations"
    s.background_home = tmp_path / "background"
    s.libraries_home = tmp_path / "lib"
    for h in (s.routines_home, s.conversations_home, s.background_home, s.libraries_home):
        h.mkdir(parents=True, exist_ok=True)
    return s


class DetachedFakeRunner(FakeRunner):
    """The shared double, specialized for the detached manager: fire writes a REAL running
    status.json (the manager polls disk), resume refuses while draining or already active
    (the manager's wake path relies on that)."""

    async def fire(self, cfg, *, reason="schedule", brief="") -> str:
        ts = "20260715-120000"
        run_dir = cfg.dir / "runs" / ts
        run_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(run_dir / "status.json",
                          {"run_id": f"{cfg.slug}:{ts}", "state": "running",
                           "pid": os.getpid(), "updated": now_iso()})
        self.active["background", cfg.slug] = ts
        self.fired.append((cfg.slug, reason))
        return f"{cfg.slug}:{ts}"

    async def resume(self, cfg, ts, *, reason="resume") -> str | None:
        # `fire` here serves background TASKS; `resume` serves the conversation OWNER a task
        # is handed back to — different homes, so the keys differ.
        if self.draining or ("conversations", cfg.slug) in self.active:
            return None
        self.resumed.append((cfg.slug, ts, reason))
        return f"{cfg.slug}:{ts}"

    # the real terminal-gated resume (it only touches registry + self.resume, so it binds
    # cleanly onto the fake) — what _wake_owner calls
    resume_terminal = Runner.resume_terminal


def detached_owner(server, slug="c-1", *, last_state="finished",
           permissions=("util-authoring", "memory")) -> os.PathLike:
    """A minimal conversation dir with one (terminal, by default) run — an idle owner."""
    d = server.conversations_home / slug
    for sub in ("inbox", "state", "artifacts"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    (d / "routine.yaml").write_text(yaml.safe_dump({
        "slug": slug, "name": "Owner", "enabled": True,
        "schedule": {"cron": "", "tz": "Europe/Berlin"},
        "workflow": {"library_slug": "converse", "library_commit": ""},
        "permissions": list(permissions),
        "capabilities": {"actions": ["write_util", "memory_read", "memory_write"],
                         "utils": [], "confirm": "creations", "runs": "last"},
        "models": {"main": "scripted-model"},
        "budgets": {"max_turns": 10},
        "fs_read_roots": ["/proj"], "fs_write_roots": ["/proj"],
    }), encoding="utf-8")
    ts = "20260715-110000"
    rd = d / "runs" / ts
    rd.mkdir(parents=True)
    atomic_write_json(rd / "status.json", {"run_id": f"{slug}:{ts}", "state": last_state,
                                           "pid": os.getpid(), "updated": now_iso()})
    return d


def detached_task(server, taskid, owner_dir, *, state="finished", summary="scrape done",
          artifact=False, pid=None) -> os.PathLike:
    """A background task dir (already materialized+fired) with a status of the given state."""
    d = server.background_home / taskid
    (d / "state").mkdir(parents=True, exist_ok=True)
    (d / "routine.yaml").write_text(yaml.safe_dump({
        "slug": taskid, "name": "scrape", "enabled": True,
        "schedule": {"cron": "", "tz": "Europe/Berlin"},
        "workflow": {"library_slug": "general-task", "library_commit": ""},
        "owner": {"slug": owner_dir.name, "dir": str(owner_dir)},
        "budgets": {"max_turns": 60},
    }), encoding="utf-8")
    ts = "20260715-120000"
    rd = d / "runs" / ts
    rd.mkdir(parents=True)
    atomic_write_json(rd / "status.json", {"run_id": f"{taskid}:{ts}", "state": state,
                                           "pid": pid if pid is not None else os.getpid(),
                                           "updated": now_iso()})
    (rd / "result.md").write_text(summary, encoding="utf-8")
    if artifact:
        (d / "artifacts").mkdir(exist_ok=True)
        (d / "artifacts" / "report.md").write_text("# report\n", encoding="utf-8")
    return d


def detached_request(server, taskid, owner_dir, *, workflow="general-task", label="scrape", prompt="do it",
             granted_roots: dict | None = None):
    atomic_write_json(server.background_home / ".requests" / f"{taskid}.json",
                      {"taskid": taskid, "prompt": prompt, "workflow": workflow,
                       "label": label, "owner": {"slug": owner_dir.name, "dir": str(owner_dir)},
                       **({"granted_roots": granted_roots} if granted_roots else {})})


# The names these builders had; an importer still using one moves to the name on the right.
_server = detached_server
_owner = detached_owner
_request = detached_request
_task = detached_task
