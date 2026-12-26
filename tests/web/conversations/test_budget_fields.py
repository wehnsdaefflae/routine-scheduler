"""A conversation can set the ceilings a routine can, when it is created and afterwards."""

from __future__ import annotations

from rsched.config import DEFAULT_BUDGETS
from rsched.web.conversations.create import BUDGET_FIELDS, ComposerForm
from servers import authed_client, seeded_server


def test_the_composer_carries_every_budget_the_loader_keeps():
    """The two structural ceilings of a run tree are not the composer's: they bound child runs,
    not a reply."""
    assert "max_cost" in BUDGET_FIELDS
    assert "ask_timeout_min" in BUDGET_FIELDS
    for name in BUDGET_FIELDS:
        assert name in DEFAULT_BUDGETS, f"{name} is not a budget the loader keeps"


def test_the_form_declares_every_ceiling_it_accepts():
    """The form forbids extras, so a field it does not declare is a 422."""
    assert ComposerForm.model_config.get("extra") == "forbid"
    for name in ("max_cost", "ask_timeout_min"):
        assert name in ComposerForm.model_fields, f"the composer would 422 on {name}"


def test_a_conversation_is_created_with_the_spend_backstop_the_form_sent(tmp_path):
    """The form's ceilings reach the conversation's own config, where every reply reads them."""
    server = seeded_server(tmp_path)
    with authed_client(server) as client:
        r = client.post("/api/conversations",
                        files={"files": ("x.txt", b"", "text/plain")},
                        data={"text": "cap my spend", "max_cost": "25",
                              "ask_timeout_min": "90"})
        assert r.status_code == 200, r.text
        slug = r.json()["slug"]
        detail = client.get(f"/api/conversations/{slug}").json()
    assert detail["budgets"]["max_cost"] == 25
    assert detail["budgets"]["ask_timeout_min"] == 90


def test_both_ceilings_are_patchable_after_create(tmp_path):
    """A ceiling settable only at create would be frozen from then on."""
    server = seeded_server(tmp_path)
    with authed_client(server) as client:
        slug = client.post("/api/conversations",
                           files={"files": ("x.txt", b"", "text/plain")},
                           data={"text": "start plain"}).json()["slug"]
        r = client.patch(f"/api/conversations/{slug}",
                         json={"budgets": {"max_cost": 10, "ask_timeout_min": 30}})
        assert r.status_code == 200, r.text
        budgets = client.get(f"/api/conversations/{slug}").json()["budgets"]
    assert (budgets["max_cost"], budgets["ask_timeout_min"]) == (10, 30)
