"""Small builders many test files need: a dev tool's path, test servers and run contexts, routines,
utils, reminders and reports as they stand on disk, and the readers of the streams a run writes.
A builder with a subject of its own lives in the module named after that subject.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import sys
import time
from concurrent.futures import CancelledError
from pathlib import Path

import pytest
import yaml

from rsched.config import ServerConfig, load_routine
from rsched.engine.budgets.ledger import Budgets
from rsched.engine.loop.run_context import RunContext
from rsched.hooks.model import Hook, addressee
from rsched.messages.reports import ledger
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.reminders import store as reminder_store
from rsched.reminders.store import Reminder
from rsched.runs.transcript import Transcript, read_events

# ---- tools ------------------------------------------------------------------------------


def tool(name: str) -> str | None:
    """A dev tool's path: PATH first, then beside the interpreter RUNNING the suite — an
    absolute-interpreter run gets no venv bin on PATH, and the container sets none at all."""
    return shutil.which(name) or shutil.which(name, path=str(Path(sys.executable).parent))


#: The marker every util-running test carries: `run_util` shells out through `uv`.
needs_uv = pytest.mark.skipif(tool("uv") is None, reason="uv required to run utils")


# ---- test websockets --------------------------------------------------------------------

def idle_socket(client, url: str, *, hold_s: float = 0.0) -> None:
    """Open a test WebSocket that receives NOTHING, hold it, and leave it CLEANLY."""
    with contextlib.suppress(CancelledError), client.websocket_connect(url):
        if hold_s:
            time.sleep(hold_s)


# ---- servers ----------------------------------------------------------------------------


def live(runner, slug: str, home: str = "routines"):
    """The runner's ActiveRun for this run, or None. `runner.active` is keyed by (home, slug)
    so the key is a pair, and a test asking about one home says which."""
    return runner.active.get((home, slug))


async def abort_live(runner, slug: str, home: str = "routines") -> bool:
    """Abort whatever run of `slug` is live, BY ITS RUN ID — what the web route does with the
    id it already holds. False when nothing of that slug is live in that home."""
    run = live(runner, slug, home)
    return bool(run) and await runner.abort(run.run_id, home)


def server_config(**attrs: object) -> ServerConfig:
    """`ServerConfig()` with `attrs` assigned after construction — the way every hand-built
    test server is made. A home it does not name stays the hermetic default
    (conftest.py's `_hermetic_home`)."""
    server = ServerConfig()
    for name, value in attrs.items():
        setattr(server, name, value)
    return server


def server_for(routine_dir: Path, **attrs: object) -> ServerConfig:
    """The server a routine made by `make_routine` runs under: its parent is the routines home,
    so `.control` logs land in tmp, and the library is a sibling `test-library` that holds only
    what a test puts there."""
    return server_config(**{"routines_home": routine_dir.parent,
                            "libraries_home": routine_dir.parent.parent / "test-library",
                            **attrs})


def tmp_server(tmp_path: Path, *, create: bool = True, **attrs: object) -> ServerConfig:
    """A server whose routines home is `tmp_path/routines`, created unless `create=False`."""
    server = server_config(routines_home=tmp_path / "routines", **attrs)
    if create:
        server.routines_home.mkdir(parents=True, exist_ok=True)
    return server


def stats_server(tmp_path: Path) -> ServerConfig:
    """Tmp routines, conversations and library homes, with the `.control` dir the run-usage
    stream lands in already there."""
    server = server_config(routines_home=tmp_path / "routines",
                           conversations_home=tmp_path / "conversations",
                           libraries_home=tmp_path / "library")
    (server.routines_home / ".control").mkdir(parents=True, exist_ok=True)
    return server


# ---- a run's context ----------------------------------------------------------------------


def run_context(routine_dir: Path, ts: str, *, server: ServerConfig | None = None,
                registry: object = None, **fields: object) -> RunContext:
    """A real root RunContext over a scaffolded routine dir: the routine's own config,
    `runs/<ts>/` with its transcript, the budgets the routine declares. `fields` are further
    RunContext fields (`grants`, `turn`, `depth`, …)."""
    cfg, _problems = load_routine(routine_dir)
    assert cfg is not None
    run_dir = routine_dir / "runs" / ts
    run_dir.mkdir(parents=True, exist_ok=True)
    return RunContext(routine=cfg, server=server if server is not None else ServerConfig(),
                      registry=registry, run_ts=ts, run_dir=run_dir,
                      transcript=Transcript(run_dir / "transcript.jsonl"),
                      budgets=Budgets.from_config(cfg.budgets), **fields)


def action_ctx(routine_dir: Path, tmp_path: Path, ts: str = "20260716-070000") -> RunContext:
    """The RunContext the file-action tests dispatch against: an empty library under
    `tmp_path`, and an empty GrantPolicy where a live run holds its own."""
    return run_context(routine_dir, ts, grants=GrantPolicy(),
                       server=server_config(libraries_home=tmp_path / "libraries"))


def set_capabilities(routine_dir: Path, **caps: object) -> None:
    """Merge `caps` into the routine.yaml `capabilities:` mapping, as a hand edit would."""
    path = routine_dir / "routine.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw["capabilities"] = {**(raw.get("capabilities") or {}), **caps}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")


def prompt_text(ep) -> str:
    """Everything the model was shown on its last call — the observations live in the message
    list, not the transcript, so this is where a rendered hold or an engine note is asserted."""
    return json.dumps(ep.calls[-1]["messages"], ensure_ascii=False)


def reminder(rid: str = "rem-1", regex: str = "^util:danger", desc: str = "it deletes the target",
             scope: str = "local", reach: str = "", kind: str = "action", owner: str = "",
             **stats: int) -> Reminder:
    """A consequence reminder as a store holds one. A curated (`global`) one reaches every
    routine unless `reach` says otherwise; `kind` is what it watches, `owner` the routine that
    set it on another; `stats` override its four-way tally."""
    return Reminder(id=rid, regex=regex, description=desc, scope=scope, kind=kind, owner=owner,
                    created_run="r:1", stats={**reminder_store.blank_stats(), **stats},
                    reach=reach or ("universal" if scope == "global" else ""))


# ---- on disk ------------------------------------------------------------------------------


def seed_local_reminders(routine_dir: Path, rows: list[Reminder], gstats: dict | None = None,
                         refused: list[dict] | None = None) -> None:
    """Seed a routine's reminders the way the write paths leave them: the store row (which
    keeps the tally) AND the hook-stream definition, which is the only place a reminder's
    definition is READ from (`reminders/liveset.py`). A row carrying an `owner` is a foreign hook
    that owner set on this routine; the rest are the routine's own. The hook home is
    `routine_dir.parent`, where `liveset.active` looks by default."""
    from rsched.hooks import mirror as hookmirror

    reminder_store.save_local(routine_dir, rows, gstats or {}, refused)
    for r in rows:
        if r.scope == "local":
            hookmirror.record_reminder(routine_dir.parent, record=r.as_record(),
                                       routine=r.owner or routine_dir.name, run_id=r.created_run,
                                       target=routine_dir.name if r.owner else "")


def hook_of_row(row: dict) -> Hook:
    """The hook one `reports.jsonl` row IS, a filing or a lifecycle fact — the exact inverse of
    `ledger.rows_for`, so a fixture seeds the stream the way the one writer leaves it. Lenient:
    the payload is assembled directly, so a row shape today's `Disposal` corrects reads back as
    what it says, and a row that is no object as a hook with an empty id."""
    row = row if isinstance(row, dict) else {}
    report_id = str(row.get("id") or "")
    ts = str(row.get("ts") or "")
    if event := str(row.get("event") or ""):
        payload: dict = {"event": event}
        for key in ("run_id", "by", "to"):
            if value := str(row.get(key) or ""):
                payload[key] = value
        return Hook(id=report_id, source="report", trigger={"kind": "send"},
                    addressee=addressee("triage"), payload=payload, delivery="next_prompt",
                    disposition="settled" if event in ledger.TERMINAL_EVENTS else "open",
                    origin={"run_id": run} if (run := str(row.get("run_id") or "")) else {},
                    ts=ts)
    filing: dict = {"title": str(row.get("title") or ""),
                    "detail": str(row.get("detail") or "")}
    if answers := str(row.get("answers") or ""):
        filing["answers"] = answers
    if row.get("closes"):
        filing["closes"] = True
    if settles := [str(i) for i in (row.get("settles") or ())]:
        filing["settles"] = settles
    if supersedes := [str(i) for i in (row.get("supersedes") or ())]:
        filing["supersedes"] = supersedes
    target = str(row.get("target") or "")
    return Hook(id=report_id, source="report", trigger={"kind": "send"},
                addressee=addressee("routine", target) if target else addressee("triage"),
                payload=filing, delivery="next_prompt", disposition="open",
                origin={"routine": str(row.get("routine") or ""),
                        "run_id": str(row.get("run_id") or "")},
                ts=ts)


def seed_reports(routines_home: Path, rows: list[dict]) -> None:
    """Append report rows the way the one writer does: the hook first (`hook_of_row`), then its
    `reports.jsonl` row. A fixture writing the ledger alone writes a state no filing reaches,
    and the read serves the hook stream only."""
    from rsched.core.paths import append_jsonl
    from rsched.hooks import store as hookstore

    ledger.reports_path(routines_home).parent.mkdir(parents=True, exist_ok=True)
    for row in rows:
        hookstore.write(routines_home, hook_of_row(row))
        append_jsonl(ledger.reports_path(routines_home), row)


def seed_report(routine_dir: Path, report: dict) -> None:
    """Seed a self-audit report the way a LIVE INSTANCE has one: the file written AND its rows
    observed onto the item stream.

    The served findings and decisions come from the stream, with `audit/report.json` its
    projection — so a fixture that only writes the file seeds a report no surface can see.
    The browser suite's is `ui_helpers.seed_report`.
    """
    from rsched.core.paths import atomic_write_json
    from rsched.items.records import observe

    audit = routine_dir / "audit"
    audit.mkdir(parents=True, exist_ok=True)
    atomic_write_json(audit / "report.json", report)
    observe(routine_dir.parent, report)


def routine_yaml(routine_dir: Path) -> dict:
    """A routine's routine.yaml as it stands on disk."""
    return yaml.safe_load((routine_dir / "routine.yaml").read_text(encoding="utf-8"))


def bare_routine(home: Path, slug: str) -> Path:
    """A routine dir whose routine.yaml names nothing but its slug."""
    d = home / slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "routine.yaml").write_text(f"slug: {slug}\n", encoding="utf-8")
    return d


def util_src(name: str, *, secrets: str = "(none)", fs: str = "none", calls: str = "(none)",
             net: str = "none") -> str:
    """A library util's main.py that is nothing but its header: what it calls, and the
    secrets, network and filesystem reach it declares."""
    return (f'"""{name} — t.\n\nusage: gu {name}\ncalls: {calls}\ntags: t\n'
            f'secrets: {secrets}\nnet: {net}\nfs: {fs}\n"""\n')


def write_util(server, name: str, **header: str) -> None:
    """Put the util `util_src(name, **header)` into the library of `server` (anything with a
    `libraries_home`)."""
    d = server.libraries_home / "utils" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.py").write_text(util_src(name, **header), encoding="utf-8")


def util_library(home: Path, name: str, body: str) -> Path:
    """A library at `home` holding one util, `name`, whose main.py is `body`; returns `home`."""
    d = home / "utils" / name
    d.mkdir(parents=True)
    (d / "main.py").write_text(body, encoding="utf-8")
    return home


def write_usage_stream(routines_home: Path, records: list[dict]) -> None:
    """The run-usage stream (`.control/workflow-usage.jsonl`) holding exactly `records`."""
    control = routines_home / ".control"
    control.mkdir(parents=True, exist_ok=True)
    (control / "workflow-usage.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def measured_run(i: int, *, slug: str = "digest", recipe: str = "c1",
                 model: str = "Opus high", effort: str = "high", engine: str = "0.396.0",
                 rules: dict | None = None, status: str = "ok", volume: int = 4_000_000,
                 met: int = 2, owed: int = 2, rebuilt: bool = False,
                 frictions: dict | None = None) -> dict:
    """One depth-0 usage record carrying the `fingerprint` and `quality` the change read models
    measure (engine/finish/runrecord.py), run `i` on 2026-10-<i> (its run id stamped in UTC, as
    `ids.run_ts` stamps one). `rebuilt` makes it a reconstructed record, its effort unknown;
    `frictions` gives it the signatures the moment test reads (measures/frictions.py), unknown
    without it."""
    return {"ts": f"2026-10-{i:02d}T07:00:00+02:00", "routine": slug,
            "run_id": f"{slug}:202610{i:02d}-050000",
            "depth": 0, "status": status, "turns": 20, "volume": volume,
            "recipe_commit": recipe, "utils": {"websearch": {"ok": 3}},
            "fingerprint": {"engine": engine, "model": model, "effort": effort,
                            "model_id": f"proxy/{model.split(maxsplit=1)[0].lower()}",
                            "deliberation": "standard", "config": "cfg1",
                            "rules": rules or {"web-research": "r1"},
                            **({"source": "reconstructed", "unknown": ["effort"]}
                               if rebuilt else {})},
            "quality": {"owed": owed, "met": met, "unmet": owed - met, "not_due": 0,
                        "stages_skipped": 0, "challenged": 0, "disputed": 0, "holds": 0,
                        "schema_retries": 0, "interventions": 0, "elapsed_s": 300,
                        "cache_read": 900, "cache_write": 100,
                        **({"frictions": frictions} if frictions is not None else {})}}


def health_events(routines_home: Path, **match: object) -> list[dict]:
    """The health stream's rows, oldest first — none while it does not exist yet — keeping
    those whose fields equal `match` (`event="run_failed"`, `routine="r"`)."""
    path = routines_home / ".control" / "health-events.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [row for row in rows if all(row[k] == v for k, v in match.items())]


def transcript_events(run_dir: Path) -> list[dict]:
    """A run's transcript events, read back the way the engine reads them."""
    return read_events(run_dir / "transcript.jsonl")[0]


def write_executable(path: Path, text: str) -> None:
    """`text` at `path` (parents created), mode 0755 — a stub the code under test runs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


# ---- processes and clients ----------------------------------------------------------------


def pid_alive(pid: int) -> bool:
    """Whether `pid` still runs — a zombie (exited, not yet collected by its init) does not."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):   # gone, or gone between the open and the read
        return False
    return not stat.rsplit(") ", 1)[1].startswith("Z")


#: A `create_routine` `produces` field that settles an outcome contract (authoring/outcome_contract.py).
PRODUCES = ["principal: the operator", "replies · count · higher — replies from people"]

OUTCOME_SCRIPT = '''# /// script
# dependencies = []
# ///
"""outcome — what this routine exists to produce, from its own state.

usage: outcome
"""
import json

print(json.dumps({"replies": 3}))
'''


def declare_outcome(routine_dir: Path, *, script: str = OUTCOME_SCRIPT) -> None:
    """Make a fixture routine answer for its outcome the way a real one must (config/outcome.py):
    the contract in routine.yaml, `scripts/outcome.py` measuring it, and a Done-when line naming
    the measure — the three halves the setup surface's outcome row checks."""
    import yaml

    path = routine_dir / "routine.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["outcome"] = {"principal": "the operator",
                      "measures": [{"id": "replies", "label": "replies from people"}]}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    (routine_dir / "scripts").mkdir(exist_ok=True)
    (routine_dir / "scripts" / "outcome.py").write_text(script, encoding="utf-8")
    main = routine_dir / "main.md"
    text = main.read_text(encoding="utf-8")
    if "## Done when" not in text:
        text += "\n## Done when\n\n- d1 — the page shows this month's replies\n"
    main.write_text(text, encoding="utf-8")
