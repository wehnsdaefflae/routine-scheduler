"""Hermetic servers for the web and engine tests: the test config.yaml and its bearer token, the
real library seed copied under a tmp home, and an authenticated client over the app.
"""

from __future__ import annotations

import shutil
from contextlib import contextmanager
from pathlib import Path

import yaml

TEST_TOKEN = "test-token"


def make_test_server(tmp_path, **overrides):
    """Write the hermetic test config.yaml (dummy endpoint + one-model catalog as the
    system model, bearer TEST_TOKEN) merged with `overrides`, and load it. The one server
    builder behind api_client and every file that needs extra homes/keys on top."""
    from rsched.config import load_server_config

    cfg = {
        "token": TEST_TOKEN,
        "routines_home": str(tmp_path / "routines"),
        "libraries_home": str(tmp_path / "library"),
        "endpoints": {"dummy": {"kind": "openai", "base_url": "http://127.0.0.1:1/v1"}},
        "models": {"m": {"endpoint": "dummy", "model": "m"}},
        "system_model": "m",
        **overrides,
    }
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    server, problems = load_server_config(tmp_path / "config.yaml")
    assert not problems
    (tmp_path / "routines").mkdir(exist_ok=True)
    return server


#: The repo's own library seed: the real workflows, rules, permissions and playbooks.
LIBRARY_SEED = Path(__file__).resolve().parents[1] / "library-seed"


def seeded_server(tmp_path, kinds=("workflows", "rules", "permissions")):
    """make_test_server over a library holding the REAL seed's `kinds` (copied, no git) and a
    tmp conversations home — what scaffolding a routine or a conversation reads."""
    lib = tmp_path / "library"
    for kind in kinds:
        shutil.copytree(LIBRARY_SEED / kind, lib / kind)
    return make_test_server(tmp_path, conversations_home=str(tmp_path / "conversations"),
                            libraries_home=str(lib))


@contextmanager
def authed_client(server, token=TEST_TOKEN):
    """A TestClient over a hermetic app for `server` — no scheduler, its lifespan entered —
    that sends the bearer `token`: the client behind api_client and every web-API file that
    builds a server of its own."""
    from fastapi.testclient import TestClient

    from rsched.web.app import create_app

    with TestClient(create_app(server, with_scheduler=False)) as c:
        c.headers["Authorization"] = f"Bearer {token}"
        yield c
