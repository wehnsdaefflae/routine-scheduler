"""A conversation can be supervised the way a routine can — D216 (d), the last part."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from rsched.config import ROUTINE_MODEL_ROLES
from rsched.config.base import DEFAULT_LADDER
from rsched.settings import configflow
from rsched.settings.patchmodels import ConversationPatch
from servers import authed_client, make_test_server

_VIEW = Path(__file__).resolve().parents[3] / "static" / "views" / "conversations"
_MODEL_LINE = _VIEW / "model-line.js"
_SETTINGS = _VIEW / "settings-panel.js"


def _conversation(tmp_path, slug: str = "c-20261106-120000"):
    """A conversation as the registry reads one, written to disk."""
    server = make_test_server(tmp_path, conversations_home=str(tmp_path / "conversations"))
    conv = server.conversations_home / slug
    conv.mkdir(parents=True, exist_ok=True)
    (conv / "routine.yaml").write_text(
        yaml.safe_dump({"slug": slug, "name": "a conversation"}), encoding="utf-8")
    (conv / "main.md").write_text("# converse\n", encoding="utf-8")
    return server, conv


@pytest.fixture
def conv(tmp_path):
    server, conv_dir = _conversation(tmp_path)
    with authed_client(server) as client:
        yield client, conv_dir


def _stored(conv_dir) -> dict:
    """What the conversation's routine.yaml says NOW — where a config save has to show up."""
    return yaml.safe_load((conv_dir / "routine.yaml").read_text(encoding="utf-8")) or {}


def test_the_conversation_vocabulary_names_the_ladder_and_its_two_knobs():
    """`configflow.CONVERSATION_PATCH_FIELDS` is what a run's `config_patch` may name for a
    conversation, and `tests/engine/loop/test_configflow.py` pins it to `ConversationPatch` one-to-one — so
    a field missing here is refused at FILING time, before any route sees it.
    """
    for key in ("ladder", "ladder_turn_interval", "oversight_turns"):
        assert key in configflow.CONVERSATION_PATCH_FIELDS, f"a patch naming {key} is refused"
        assert key in ConversationPatch.model_fields, f"the PATCH would 422 on {key}"


def test_the_conversation_detail_serves_the_ladder_the_way_the_routine_page_does(conv):
    """The routine GET serves `ladder`, `ladder_turn_interval`, `oversight_turns` and the
    DERIVED value a blank field falls back to. A control cannot render a knob the payload does
    not carry, so the GET is half the gap.
    """
    client, conv_dir = conv
    detail = client.get(f"/api/conversations/{conv_dir.name}").json()
    assert detail["ladder"] == {**DEFAULT_LADDER}
    assert detail["ladder_turn_interval"] >= 1
    assert "oversight_turns" in detail           # null means DERIVED, not unset
    assert detail["oversight_turns_derived"] >= 1
    assert "max_child_depth" in detail          # the ceiling the switch warns against


def test_the_ladder_is_patchable_and_lands_where_the_engine_reads_it(conv):
    """End to end: `ladder` is CONFIG (routine.yaml, the user's authority surface) and the two
    turn knobs are TUNING (tuning.yaml, recipe-classed) — the same split the routine PATCH
    writes, so "supervise this conversation" means the same thing in both homes.
    """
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
    """`patch_merge.apply_ladder` refuses every bad value instead of letting the loader degrade
    it toward OFF — a user told "saved" who got a silently disabled ladder is the failure it
    exists to prevent. The conversation PATCH routes through that same helper, not a copy, and
    the turn knobs through the same `MIN_OVERSIGHT_TURNS` floor the routine PATCH applies.
    """
    client, conv_dir = conv
    r = client.patch(f"/api/conversations/{conv_dir.name}", json={"ladder": {"rung_height": 0}})
    assert r.status_code == 400, r.text
    assert "rung_height" in r.text
    assert "ladder" not in _stored(conv_dir), "a refused patch wrote anyway"
    bad = client.patch(f"/api/conversations/{conv_dir.name}", json={"ladder_turn_interval": 1})
    assert bad.status_code == 400, bad.text


def test_the_supervisor_role_is_a_conversation_role_too(conv):
    """`config.base.MODEL_KINDS` has carried `supervisor` since D164 and the conversation GET
    serves every `ROUTINE_MODEL_ROLES` key — so the role was already half-present. What it
    lacked was a surface that keeps it.
    """
    assert "supervisor" in ROUTINE_MODEL_ROLES
    client, conv_dir = conv
    assert "supervisor" in client.get(f"/api/conversations/{conv_dir.name}").json()["models"]


def test_the_header_save_keeps_a_stored_supervisor_instead_of_erasing_it():
    """`validate_models` replaces the block wholesale, so a role the header's save omits is a
    deletion, not a no-op: the supervisor's pick has to be in what it hands on, and every role
    handed on in what it sends. The PATCH itself is pinned in a browser
    (tests/ui/routine/settings/test_effort_setting.py).
    """
    source = _MODEL_LINE.read_text(encoding="utf-8")
    picked = source[source.index("const picked = "):source.index("async function save(")]
    assert "supervisor: supervisor.value" in picked, \
        "the header's model save drops a stored supervisor role"
    kept = source[source.index("function modelsToSave"):source.index("export function modelLine")]
    assert "{ ...picked," in kept


def test_the_header_mounts_the_ladder_controls_the_routine_page_uses():
    """One component, two homes: `ladderSwitch` + `ladderIntervals` already exist and already
    speak the server's vocabulary (its `MIN_TURNS` mirrors `config/base.MIN_OVERSIGHT_TURNS`,
    its derived-turns hint mirrors `oversight_turns_for`). A second copy of those controls would
    drift from those floors, which is exactly what `settings/ladder.js` was extracted to stop.
    """
    source = _SETTINGS.read_text(encoding="utf-8")
    assert "settings/ladder.js" in source, "the header does not import the ladder component"
    assert "ladderPanel" in source, "the header does not mount the ladder panel"
    panel = (_VIEW.parents[1] / "components" / "settings" / "ladder.js").read_text(
        encoding="utf-8")
    body = panel[panel.index("export function ladderPanel"):]
    assert "ladderSwitch(" in body and "ladderIntervals(" in body, \
        "ladderPanel reimplements the controls instead of composing them"
