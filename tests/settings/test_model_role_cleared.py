"""A save replaces the whole map of model roles, so leaving one out clears it. That stays possible, and
the health stream says which role was lost and what it held."""

from __future__ import annotations

import pytest
import yaml

from helpers import health_events, routine_yaml
from rsched.settings.patch_merge import cleared_roles


@pytest.mark.parametrize(("stored", "sent", "cleared"), [
    ({"main": "m", "uncensored": "m"}, {"main": "m"}, [("uncensored", "m")]),
    ({"main": "m", "uncensored": "m"}, {"main": "m", "uncensored": ""}, [("uncensored", "m")]),
    ({"main": "m", "uncensored": "m"}, {}, [("main", "m"), ("uncensored", "m")]),
    ({"main": "m", "uncensored": "m"}, {"main": "m", "uncensored": "m"}, []),
    ({"main": "m", "uncensored": "m"}, {"main": "other", "uncensored": "m"}, []),
    ({}, {"main": "m"}, []),
    (None, None, []),
])
def test_a_role_is_lost_when_it_names_no_model_any_more(stored, sent, cleared):
    assert cleared_roles(stored, sent) == cleared


@pytest.fixture
def save(api_client, make_routine):
    """Save fields of a routine holding three roles; returns (status, roles stored, rows filed)."""
    client, tmp = api_client
    d = make_routine(slug="testr")
    (d / "routine.yaml").write_text(yaml.safe_dump({
        **routine_yaml(d), "models": {"main": "m", "tool_call": "m", "uncensored": "m"}}),
        encoding="utf-8")

    def patch(**sent) -> tuple[int, list[str], list[dict]]:
        status = client.patch("/api/routines/testr", json=sent).status_code
        return (status, sorted(routine_yaml(d)["models"]),
                health_events(tmp / "routines", event="model_role_cleared"))
    return patch


def test_a_role_left_out_is_cleared_and_each_loss_is_one_row(save):
    """No run was going, so the row names none."""
    status, stored, rows = save(models={"main": "m"})
    assert (status, stored) == (200, ["main"])
    assert [(r["routine"], r["run_id"], r["role"], r["model"]) for r in rows] == [
        ("testr", "", "tool_call", "m"), ("testr", "", "uncensored", "m")]
    assert all(r["role"] in r["detail"] for r in rows)


@pytest.mark.parametrize(("sent", "status"), [
    ({"models": {"main": "m", "tool_call": "m", "uncensored": "m"}}, 200),
    ({"models": {"main": "no-such-model"}}, 400),
    # another field of the same save is what was refused
    ({"models": {"main": "m"}, "pattern": "no-such"}, 400),
])
def test_a_save_that_loses_no_role_files_nothing(save, sent, status):
    """A refused save wrote nothing, and a row saying it did would send its reader after a loss
    that never happened."""
    assert save(**sent) == (status, ["main", "tool_call", "uncensored"], [])
