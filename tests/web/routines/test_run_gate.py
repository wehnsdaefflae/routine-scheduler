"""The run gate is set from the console, beside the schedule."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from rsched.core.paths import read_yaml


@pytest.fixture
def client(tmp_path, make_routine):
    from rsched.config import ServerConfig
    from rsched.web.app import create_app

    # make_routine writes into tmp_path/routines/<slug> itself and returns that dir
    home = make_routine(slug="gated").parent
    cfg = ServerConfig(token="tok", routines_home=home,
                       conversations_home=tmp_path / "conversations",
                       background_home=tmp_path / "background",
                       libraries_home=tmp_path / "library")
    for d in (cfg.conversations_home, cfg.background_home, cfg.libraries_home):
        d.mkdir(parents=True, exist_ok=True)
    app = create_app(cfg, with_scheduler=False)
    return TestClient(app), cfg


AUTH = {"Authorization": "Bearer tok"}
QUIET = [{"kind": "max_quiet", "days": 7}]


def test_the_detail_payload_carries_the_gate_so_the_page_can_render_it(client):
    """Without it the control would show every routine as ungated."""
    c, _cfg = client
    d = c.get("/api/routines/gated", headers=AUTH).json()
    assert "run_gate" in d, "the config page cannot render a field the API never returns"
    assert d["run_gate"] == {"enabled": False, "timeout_s": 30, "checks": [],
                           "run_written": True}   # the default


def test_enabling_the_gate_from_the_page_persists_it(client):
    c, cfg = client
    r = c.patch("/api/routines/gated", headers=AUTH,
                json={"run_gate": {"enabled": True, "timeout_s": 45, "checks": QUIET}})
    assert r.status_code == 200, r.text
    assert "run_gate" in r.json()["updated"], r.json()

    stored = read_yaml(cfg.routines_home / "gated" / "routine.yaml", {})
    assert stored["run_gate"] == {"enabled": True, "timeout_s": 45, "checks": QUIET,
                                 "run_written": True}
    assert c.get("/api/routines/gated", headers=AUTH).json()["run_gate"]["enabled"] is True


def test_one_save_carries_the_schedule_and_the_gate_without_clobbering_either(client):
    """The gate sits inside the Schedule section, whose one save sends both."""
    c, _cfg = client
    r = c.patch("/api/routines/gated", headers=AUTH,
                json={"schedule": {"friendly": {"frequency": "daily", "time": "06:30"}},
                      "run_gate": {"enabled": True, "timeout_s": 20, "checks": QUIET}})
    assert r.status_code == 200, r.text
    updated = r.json()["updated"]
    assert "run_gate" in updated and "schedule" in updated, updated

    d = c.get("/api/routines/gated", headers=AUTH).json()
    assert d["run_gate"] == {"enabled": True, "timeout_s": 20, "checks": QUIET,
                           "run_written": True}
    assert d["schedule_friendly"] == {"frequency": "daily", "time": "06:30"}


def test_a_gate_timeout_outside_the_allowed_range_is_refused(client):
    """RunGateConfig bounds the timeout 1..300; the page must not be able to store a value
    the daemon would then reject at admission time."""
    c, _cfg = client
    assert c.patch("/api/routines/gated", headers=AUTH,
                   json={"run_gate": {"enabled": True, "timeout_s": 0}}).status_code == 422
    assert c.patch("/api/routines/gated", headers=AUTH,
                   json={"run_gate": {"enabled": True, "timeout_s": 9999}}).status_code == 422
