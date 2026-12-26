"""A model's id is picked from what its endpoint itself serves, and typed only where the endpoint
cannot say, with the reason beside the field."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from rsched.endpoints.base import EndpointError
from rsched.endpoints.catalog import providers
from rsched.endpoints.instrument import InstrumentedEndpoint
from rsched.web.settings import endpoint_probe
from settings_page import NOWHERE, add_models, call, card, edit_model, open_settings_section, saved

UNCHOSEN = "— choose a model id —"
RAW = 'proxy: HTTP 404: {"error":{"message":"Requested entity was not found."}}'


@pytest.fixture
def serving(ui, ui_page, monkeypatch):
    """Open the page over one endpoint, "ep", whose own listing answers as told, and one model of
    it, "held"."""
    def open_with(listing: dict) -> None:
        monkeypatch.setattr(providers, "list_ids", lambda _endpoint: listing)
        add_models(ui, ui_page, "held")
        open_settings_section(ui, ui_page, "endpoints")

    return open_with


def _new_model(page):
    form = page.locator("details.panel", has_text="+ add model")
    form.locator("summary").click()
    return form, form.get_by_label("model id", exact=True)


def _add(ui, page, form, name: str) -> str:
    """Store the filled form under `name`; returns the id it was stored with."""
    form.get_by_placeholder("name (e.g. gpt-4o)").fill(name)
    form.get_by_role("button", name="add model", exact=True).click()
    expect(page.locator("strong", has_text=name).first).to_be_visible()
    return saved(ui).models[name].model


def test_a_new_models_id_is_picked_from_the_endpoints_list(ui, ui_page, serving):
    """Nothing is chosen at first, and the pick is what is stored."""
    serving({"ok": True, "ids": ["alpha-1", "beta-2"]})
    form, picker = _new_model(ui_page)
    expect(picker).to_have_js_property("tagName", "SELECT")
    expect(picker.locator("option")).to_have_text([UNCHOSEN, "alpha-1", "beta-2"])
    expect(form).to_contain_text("2 offered by this endpoint")
    picker.select_option("beta-2")
    assert _add(ui, ui_page, form, "newcomer") == "beta-2"


def test_a_stored_id_the_list_lacks_stays_selected_and_is_marked(ui, ui_page, serving):
    """A save of another field must not swap the model for whatever comes first in the list."""
    serving({"ok": True, "ids": ["alpha-1"]})
    model = edit_model(ui_page, "held")
    picker = model.get_by_label("model id", exact=True)
    expect(picker).to_have_value("held-id")
    expect(picker.locator("option")).to_have_text(["held-id (not listed)", "alpha-1"])
    model.get_by_role("button", name="save changes", exact=True).click()
    expect(ui_page.locator("#toast")).to_contain_text("held: updated")
    assert saved(ui).models["held"].model == "held-id"


@pytest.mark.parametrize(("listing", "said"), [
    ({"ok": False, "error": "The endpoint's model listing answered HTTP 401; check its key."},
     ["answered HTTP 401", "type the id"]),
    ({"ok": True, "ids": []}, ["lists no models"])], ids=["refused", "empty"])
def test_without_a_list_the_id_is_typed_and_the_reason_said(ui, ui_page, serving, listing, said):
    """An empty dropdown would leave no way to add a model, and no idea why."""
    serving(listing)
    form, box = _new_model(ui_page)
    expect(box).to_have_js_property("tagName", "INPUT")
    for words in said:
        expect(form).to_contain_text(words)
    box.fill("by-hand-id")
    assert _add(ui, ui_page, form, "typed") == "by-hand-id"


def test_the_endpoints_test_offers_the_same_ids_and_explains_a_failure(
        ui, ui_page, serving, monkeypatch):
    """What the error means stands above the words it came in: a proxy can list a model that its
    provider has not enabled for the account."""
    def fail(_self, *_args, **_kwargs):
        raise EndpointError(RAW)

    monkeypatch.setattr(InstrumentedEndpoint, "complete", fail)
    serving({"ok": True, "ids": ["alpha-1", "beta-2"]})
    endpoint = ui_page.locator("div.panel", has=ui_page.get_by_label("model to test")).last
    picker = endpoint.get_by_label("model to test", exact=True)
    expect(picker.locator("option")).to_have_text([UNCHOSEN, "alpha-1", "beta-2"])
    test = endpoint.get_by_role("button", name="test", exact=True)
    test.click()
    expect(ui_page.locator("#toast")).to_contain_text("enter a model id to test")

    picker.select_option("alpha-1")
    test.click()
    hint = endpoint.locator("[data-test-hint]")
    expect(hint).to_contain_text("not enabled for this account")
    assert endpoint_probe.explain_failure(RAW) in hint.inner_text().replace("\n", " ")
    expect(endpoint.locator(".test-result")).to_contain_text("Requested entity was not found")


def test_a_saved_endpoint_is_asked_for_its_models_again(ui, ui_page):
    """A list refused for want of a key must not outlive the save that brings the key."""
    call(ui, ui_page, "POST", "endpoints",
         {"name": "relist", "kind": "openai", "base_url": NOWHERE})
    answers = [{"ok": False, "error": "check its key"}, {"ok": True, "ids": ["alpha-1"]}]
    ui_page.route("**/api/settings/endpoints/relist/model-ids",
                  lambda r: r.fulfill(json=answers.pop(0)))
    open_settings_section(ui, ui_page, "endpoints")
    endpoint = card(ui_page, "relist")
    expect(endpoint).to_contain_text("check its key")
    endpoint.locator('input[type="password"]').fill("sk-new")
    endpoint.get_by_role("button", name="save key").click()
    expect(endpoint).to_contain_text("1 offered by this endpoint")
