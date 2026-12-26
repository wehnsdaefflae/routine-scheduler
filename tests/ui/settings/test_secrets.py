"""Secrets are written and never read back: the page shows their names, what still needs one and in
what form, and keeps no copy of a value anywhere."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from rsched.secrets import store as secrets
from settings_page import (
    KEY_NAME,
    call,
    card,
    fill_secret,
    open_settings_section,
    refuse,
    set_secret,
    toast,
)

VALUE = 'textarea[placeholder="value"]'


def _declare(ui, name: str, secret: str, words: str = "") -> None:
    """A util in the library that declares `secret`, documented by `words`."""
    util = ui.tmp / "library" / "utils" / name / "main.py"
    util.parent.mkdir(parents=True, exist_ok=True)
    util.write_text(
        "# /// script\n# dependencies = []\n# ///\n"
        f'"""{name} — demo util.\n\nusage: gu {name}\ncalls: (none)\nsecrets: {secret}\n'
        f'tags: test\nnet: none\nfs: roots\n\n{words}\n"""\n', encoding="utf-8")


def _fill_map_entry(page, value: str, *, open_form: bool = True):
    """Type an entry "acme" of the map FTP_SOURCES; returns the button that stores it."""
    if open_form:
        page.locator('[data-add="map-entry"] summary').click()
    for field, typed in (("key", "FTP_SOURCES"), ("name", "acme"), ("value", value)):
        page.locator(f'[data-map-entry="{field}"]').fill(typed)
    return page.get_by_role("button", name="add / replace entry")


def test_the_table_leads_with_what_still_needs_a_value(ui, ui_page):
    """That is the question it answers, so the missing come first, with their number, and not in the
    alphabet's order. A secret its util can do without is no nag."""
    _declare(ui, "needy", "ZZZ_REQUIRED")
    _declare(ui, "casual", "AAA_OPTIONAL?")
    open_settings_section(ui, ui_page, "secrets")
    expect(ui_page.locator('[data-secret-status="AAA_OPTIONAL"]')).to_have_text("optional")
    order = ui_page.locator("table.list tr").evaluate_all(
        """rows => rows.map((r) => r.classList.contains('subhead') ? r.textContent.trim()
             : r.querySelector('[data-secret-status]')?.dataset.secretStatus || '')""")
    head = next(row for row in order if row.startswith("needs a value"))
    assert re.search(r"needs a value · \d+", head), head
    assert order.index(head) < order.index("ZZZ_REQUIRED") < order.index("AAA_OPTIONAL"), order


def test_a_needed_secret_shows_the_form_its_util_expects(ui, ui_page):
    """The util's own words, where the value is typed: a structured one cannot be guessed."""
    _declare(ui, "ftpdemo", "FTP_SOURCES",
             "FTP_SOURCES is a JSON map {name: {host, user, pass, port?, tls?, dir?}}.")
    open_settings_section(ui, ui_page, "secrets")
    form = ui_page.locator('[data-secret-fmt="FTP_SOURCES"]')
    form.locator("summary").click()
    expect(form).to_contain_text("host, user, pass")


def test_a_pasted_value_keeps_its_line_breaks(ui, ui_page):
    """A private key without them is none."""
    open_settings_section(ui, ui_page, "secrets")
    set_secret(ui_page, "TEST_PEM_KEY", "line-one\nline-two")
    assert secrets.load_secrets()["TEST_PEM_KEY"] == "line-one\nline-two"


@pytest.mark.parametrize("section", ["secrets", "endpoints", "decisions", "machines",
                                     "connections", "server"])
def test_a_stored_value_is_shown_nowhere_on_the_page(ui, ui_page, section):
    """Names alone. The whole page is searched, its fields and its markup too, and every answer the
    daemon gave it, for the value of a plain secret, of a map's entry and of an endpoint's own
    key."""
    secrets.set_secret("KNOWN_KEY", "plain-s3cret")
    secrets.set_secret("OPENROUTER_API_KEY", "named-s3cret")
    secrets.set_secret("FTP_SOURCES", '{"acme": {"pass": "map-s3cret"}}')
    call(ui, ui_page, "POST", "endpoints", {
        "name": "keyed", "kind": "openai", "api_key": "inline-s3cret"})
    call(ui, ui_page, "POST", "decision-endpoints", {
        "name": "judge", "protocol": "systemone", "api_key": "judge-s3cret"})
    answers = []
    ui_page.on("response", lambda r: answers.append(r) if "/api/" in r.url else None)
    open_settings_section(ui, ui_page, section)
    expect(ui_page.locator("tr", has_text="KNOWN_KEY")).to_have_count(1)
    expect(ui_page.locator('[data-map="FTP_SOURCES"]')).to_contain_text("acme")
    expect(card(ui_page, "keyed")).to_be_visible()
    expect(ui_page.locator('[data-decision-endpoint="judge"]')).to_be_visible()
    ui_page.wait_for_load_state("networkidle")
    shown = ui_page.content() + "".join(ui_page.locator("input, textarea").evaluate_all(
        "fields => fields.map((f) => f.value)"))
    assert "s3cret" not in shown
    told = [answer.url for answer in answers
            if "json" in answer.headers.get("content-type", "") and "s3cret" in answer.text()]
    assert told == []


def test_a_typed_value_leaves_no_copy_behind(ui, ui_page):
    """Stored, it is gone from its field, and neither of the browser's stores kept a draft of it."""
    open_settings_section(ui, ui_page, "secrets")
    set_secret(ui_page, "LEAK_PROBE", "plain-s3cret")
    _fill_map_entry(ui_page, '{"host": "h", "pass": "map-s3cret"}').click()
    expect(ui_page.locator('[data-map="FTP_SOURCES"]')).to_contain_text("acme")
    # read once and not waited for: a draft put back is what is being looked for
    assert ui_page.locator(VALUE).input_value() == ""
    assert ui_page.locator('[data-map-entry="value"]').input_value() == ""
    kept = ui_page.evaluate(
        "() => JSON.stringify([Object.entries(sessionStorage), Object.entries(localStorage)])")
    assert "s3cret" not in kept


def test_a_refused_secret_keeps_its_name_and_not_its_value(ui, ui_page):
    """The value leaves its field with the request that carries it, whatever becomes of that. The
    name is no secret, and is what the person would have to type again."""
    open_settings_section(ui, ui_page, "secrets")
    seen = refuse(ui_page, "**/api/settings/secrets")
    fill_secret(ui_page, "REFUSED_KEY", "s3cret").click()
    expect(toast(ui_page)).to_contain_text("refused by the test")
    assert seen == [{"key": "REFUSED_KEY", "value": "s3cret"}]
    expect(ui_page.get_by_placeholder(KEY_NAME)).to_have_value("REFUSED_KEY")
    expect(ui_page.locator(VALUE)).to_have_value("")


def test_a_refused_map_entry_keeps_its_names_and_not_its_value(ui, ui_page):
    """One that does not parse is never sent: it stays to be mended, and what is said about it does
    not quote it."""
    open_settings_section(ui, ui_page, "secrets")
    seen = refuse(ui_page, "**/api/settings/secrets/FTP_SOURCES/entry")
    value = ui_page.locator('[data-map-entry="value"]')
    _fill_map_entry(ui_page, '{"pass": s3cret}').click()
    expect(toast(ui_page)).to_have_text("the entry value must be valid JSON")
    expect(value).to_have_value('{"pass": s3cret}')
    _fill_map_entry(ui_page, '{"pass": "s3cret"}', open_form=False).click()
    expect(toast(ui_page)).to_contain_text("refused by the test")
    assert seen == [{"name": "acme", "value": {"pass": "s3cret"}}]
    expect(ui_page.locator('[data-map-entry="key"]')).to_have_value("FTP_SOURCES")
    expect(ui_page.locator('[data-map-entry="name"]')).to_have_value("acme")
    expect(value).to_have_value("")


@pytest.mark.parametrize(("section", "route", "body"), [
    ("endpoints", "endpoints", {"name": "keyed", "kind": "openai"}),
    ("decisions", "decision-endpoints", {"name": "keyed", "protocol": "systemone"})],
    ids=["endpoint", "decision-endpoint"])
def test_a_refused_endpoint_key_leaves_its_field(ui, ui_page, section, route, body):
    """It is a credential like the others, sent without the blanks a paste brings along."""
    call(ui, ui_page, "POST", route, body)
    open_settings_section(ui, ui_page, section)
    seen = refuse(ui_page, f"**/api/settings/{route}/keyed")
    endpoint = card(ui_page, "keyed")
    key = endpoint.locator('input[type="password"]')
    key.fill(" sk-s3cret ")
    endpoint.get_by_role("button", name="save key").click()
    expect(toast(ui_page)).to_contain_text("refused by the test")
    assert [body["api_key"] for body in seen] == ["sk-s3cret"]
    expect(key).to_have_value("")
