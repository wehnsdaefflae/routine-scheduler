"""What the web tests of decisions and conversations put on disk: a question a routine is waiting
on, a conversation as the registry reads one, a server with a tmp conversations home, and a client
that starts no engine.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from rsched.config import ModelConfig, ServerConfig
from rsched.core.paths import atomic_write_json
from run_builders import mk_run
from servers import authed_client, make_test_server

#: The run id `quiet_runner_client` gives every run it pretends to start.
QUIET_TS = "20260712-120000"


def pending_question(owner_dir: Path, qid: str = "q-1", **fields: object) -> Path:
    """File one open question of the routine or conversation in `owner_dir`; `fields` are laid
    over a plain deferred question with no options. Returns the record's path."""
    path = owner_dir / "questions" / "pending" / f"{qid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {"qid": qid, "question": "Which one?", "options": [],
                             "asked": "2026-01-05T08:00:00+00:00", "mode": "deferred", **fields})
    return path


def access_request(owner_dir: Path, *entities: str, qid: str = "q-1", **fields: object) -> Path:
    """File one open access request for `entities`."""
    return pending_question(owner_dir, qid, **{"question": "May I?", "type": "request",
                                               "request": list(entities), **fields})


def conversation_server(tmp_path: Path, **overrides: object) -> ServerConfig:
    """make_test_server with its conversations home under `tmp_path` as well."""
    return make_test_server(tmp_path, conversations_home=str(tmp_path / "conversations"),
                            **overrides)


def bare_conversation(home: Path, slug: str = "c-20260105-080000", **cfg: object) -> Path:
    """The least a conversations `home` must hold for the registry to read `slug` as one. `cfg`
    are further routine.yaml keys."""
    conv = home / slug
    conv.mkdir(parents=True, exist_ok=True)
    (conv / "routine.yaml").write_text(
        yaml.safe_dump({"slug": slug, "name": "a conversation", **cfg}), encoding="utf-8")
    (conv / "main.md").write_text("# converse\n", encoding="utf-8")
    return conv


def tiny_window_model(server: ServerConfig, name: str = "tiny") -> None:
    """Add a catalog model whose output reservation alone fills its window, which the harness
    cannot run."""
    server.models[name] = ModelConfig(name=name, endpoint="dummy", model="t",
                                      context_tokens=16_384, max_tokens=16_384)


@contextmanager
def quiet_runner_client(server: ServerConfig) -> Iterator[TestClient]:
    """An authenticated client whose runner starts no engine: `fire` leaves a running run dir and
    `resume` nothing. Both are recorded as `(verb, slug)` on `app.state.runner.calls`."""
    with authed_client(server) as client:
        calls: list[tuple[str, str]] = []

        async def fire(cfg, *, reason="x"):
            mk_run(cfg.dir, QUIET_TS, "running", turn=0)
            calls.append(("fire", cfg.slug))
            return f"{cfg.slug}:{QUIET_TS}"

        async def resume(cfg, ts, *, reason="x"):
            calls.append(("resume", cfg.slug))
            return f"{cfg.slug}:{ts}"

        runner = client.app.state.runner
        runner.fire, runner.resume, runner.calls = fire, resume, calls
        yield client
