"""A catalog model may carry a "when to use" note: it is stored with the model, dropped when it is
blank, and told to the run that is choosing beside the name (D279)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ctx_builders import make_ctx
from helpers import server_config
from rsched.config import ModelConfig, ModelRef
from rsched.engine.models.listmodels import do_list_models


@pytest.mark.parametrize("note", ["cheap and blunt — never for a judgement", ""],
                         ids=["a note", "a blank one"])
def test_the_note_survives_the_settings_round_trip(api_client, note):
    """What the card reads back is what was sent, and a model without advice stores no key."""
    c, _tmp = api_client
    sent = {"name": "scribe", "endpoint": "dummy", "model": "prov/scribe", "note": note}
    assert c.post("/api/settings/models", json=sent).status_code == 200

    def row(route: str) -> dict:
        return next(m for m in c.get(route).json()["models"] if m["name"] == "scribe")

    assert row("/api/settings/endpoints")["note"] == note
    assert (row("/api/settings/models").get("note") or "") == note


@pytest.mark.parametrize(("note", "told"), [
    ("the only one here with vision", {"when_to_use": "the only one here with vision"}),
    ("", {})], ids=["a note", "none"])
def test_a_run_choosing_a_model_reads_the_note_beside_its_name(tmp_path, note, told):
    """A model without one carries no key: a blank line would read as an opinion nobody recorded,
    and costs prompt bytes on every model of the catalog."""
    def resolve(name, *_a):
        return SimpleNamespace(), ModelRef("ep", f"{name}-model", name=name)

    server = server_config(routines_home=tmp_path, models={
        "m": ModelConfig(name="m", endpoint="dummy", model="prov/m", note=note)})
    ctx = make_ctx(tmp_path, server=server, registry=SimpleNamespace(
        for_model=resolve, resolve=resolve, for_uncensored=lambda *_a: None))
    [row] = do_list_models(ctx)["models"]
    assert {k: v for k, v in row.items() if k == "when_to_use"} == told
    assert row["name"] == "m"
