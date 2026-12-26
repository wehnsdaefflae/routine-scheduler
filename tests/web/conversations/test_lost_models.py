"""A conversation or routine whose config names a model the catalog has since lost: the other roles
stay editable, and the lost name is judged again as soon as somebody newly picks it."""

from __future__ import annotations

import pytest
import yaml

from decision_builders import quiet_runner_client
from servers import seeded_server


@pytest.fixture
def client(tmp_path):
    server = seeded_server(tmp_path)
    with quiet_runner_client(server) as c:
        yield c, server


@pytest.fixture(params=["conversations", "routines"])
def config(client, make_routine, request):
    """(its PATCH, its routine.yaml) with `main` and `decision` naming models nobody serves."""
    c, server = client
    if request.param == "conversations":
        slug = c.post("/api/conversations", data={"text": "hello"}).json()["slug"]
        path = server.conversations_home / slug / "routine.yaml"
    else:
        path = make_routine("lost-model") / "routine.yaml"
        slug = "lost-model"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["models"] = {"main": "gone", "decision": "gone-too"}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return lambda models: c.patch(f"/api/{request.param}/{slug}", json={"models": models}), path


def _models(path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["models"]


def test_another_role_is_saved_beside_a_lost_model(config):
    patch, path = config
    sent = {"main": "gone", "decision": "gone-too", "supervisor": "m"}
    answer = patch(sent)
    assert answer.status_code == 200, answer.text
    assert _models(path) == sent


def test_a_lost_model_is_refused_for_a_role_that_did_not_have_it(config):
    patch, path = config
    before = _models(path)
    answer = patch({**before, "supervisor": "gone"})
    assert answer.status_code == 400 and "models.supervisor" in answer.text
    assert _models(path) == before
