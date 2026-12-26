"""A conversation can be supervised the way a routine can: its ladder, the two turn knobs and the
supervisor role."""

from __future__ import annotations

import pytest
import yaml

from decision_builders import bare_conversation, conversation_server
from rsched.config import ROUTINE_MODEL_ROLES
from rsched.config.base import DEFAULT_LADDER
from rsched.settings import configflow
from rsched.settings.patchmodels import ConversationPatch
from servers import authed_client


@pytest.fixture
def conv(tmp_path):
    server = conversation_server(tmp_path)
    conv_dir = bare_conversation(server.conversations_home)
    with authed_client(server) as client:
        yield client, conv_dir


def _stored(conv_dir) -> dict:
    """What the conversation's routine.yaml says NOW — where a config save has to show up."""
    return yaml.safe_load((conv_dir / "routine.yaml").read_text(encoding="utf-8")) or {}


def test_the_conversation_vocabulary_names_the_ladder_and_its_two_knobs():
    """A field missing from `CONVERSATION_PATCH_FIELDS` is refused when a run files the patch,
    before any route sees it."""
    for key in ("ladder", "ladder_turn_interval", "oversight_turns"):
        assert key in configflow.CONVERSATION_PATCH_FIELDS, f"a patch naming {key} is refused"
        assert key in ConversationPatch.model_fields, f"the PATCH would 422 on {key}"


def test_the_conversation_detail_serves_the_ladder_the_way_the_routine_page_does(conv):
    """A control cannot render a knob the payload does not carry, nor what a blank field falls
    back to."""
    client, conv_dir = conv
    detail = client.get(f"/api/conversations/{conv_dir.name}").json()
    assert detail["ladder"] == {**DEFAULT_LADDER}
    assert detail["ladder_turn_interval"] >= 1
    assert "oversight_turns" in detail           # null means DERIVED, not unset
    assert detail["oversight_turns_derived"] >= 1
    assert "max_child_depth" in detail          # the ceiling the switch warns against


def test_the_ladder_is_patchable_and_lands_where_the_engine_reads_it(conv):
    """The ladder is config (routine.yaml) and the turn knobs are tuning (tuning.yaml), as in a
    routine."""
    client, conv_dir = conv
    r = client.patch(f"/api/conversations/{conv_dir.name}",
                     json={"ladder": {"enabled": True, "rung_height": 2},
                           "ladder_turn_interval": 12})
    assert r.status_code == 200, r.text
    assert _stored(conv_dir)["ladder"] == {"enabled": True, "rung_height": 2}
    tuning = yaml.safe_load((conv_dir / "tuning.yaml").read_text(encoding="utf-8")) or {}
    assert tuning["ladder_turn_interval"] == 12
    detail = client.get(f"/api/conversations/{conv_dir.name}").json()
    assert detail["ladder"]["enabled"] is True
    assert detail["ladder_turn_interval"] == 12


def test_a_bad_rung_height_is_refused_rather_than_saved_as_a_disabled_ladder(conv):
    """The loader degrades a bad value towards OFF, so a save that accepted one would report a
    ladder that never runs."""
    client, conv_dir = conv
    r = client.patch(f"/api/conversations/{conv_dir.name}", json={"ladder": {"rung_height": 0}})
    assert r.status_code == 400, r.text
    assert "rung_height" in r.text
    assert "ladder" not in _stored(conv_dir), "a refused patch wrote anyway"
    bad = client.patch(f"/api/conversations/{conv_dir.name}", json={"ladder_turn_interval": 1})
    assert bad.status_code == 400, bad.text


def test_the_supervisor_role_is_a_conversation_role_too(conv):
    """The header cannot keep a role the detail does not serve."""
    assert "supervisor" in ROUTINE_MODEL_ROLES
    client, conv_dir = conv
    assert "supervisor" in client.get(f"/api/conversations/{conv_dir.name}").json()["models"]
