"""What a person typed and did not send is kept as a draft, unless it looks like a credential."""

from __future__ import annotations

FIELDS = [
    # (attributes, persisted?)
    ({"placeholder": "notes for later"}, True),                     # the ordinary draft
    ({"placeholder": "paste the code the page shows"}, False),
    ({"placeholder": "value", "style": "-webkit-text-security:disc"}, False),
    ({"placeholder": "anything", "data-secret": ""}, False),
    ({"placeholder": "anything else", "autocomplete": "new-password"}, False),
    ({"aria-label": "api key"}, False),
    ({"placeholder": "kept", "data-persist": "draft-code-review"}, True),   # explicit opt-in
]


def test_credential_shaped_fields_are_never_kept_as_drafts(ui, ui_page):
    """The draft store is readable by every script of the page and outlives the field. A field is
    recognised by any of its marks, and only an explicit one keeps it."""
    ui_page.goto(f"{ui.url}/#/")
    ui_page.wait_for_selector(".topbar")
    ui_page.evaluate("""(fields) => {
        const box = document.createElement("div");
        box.id = "fp-probe";
        fields.forEach(([attrs], i) => {
            const t = document.createElement("textarea");
            for (const [k, v] of Object.entries(attrs)) t.setAttribute(k, v);
            t.dataset.probe = String(i);
            box.append(t);
        });
        // beside #view and not in it: the router replaces what is in there
        document.body.append(box);
    }""", FIELDS)
    for i, _ in enumerate(FIELDS):
        ui_page.locator(f'[data-probe="{i}"]').fill(f"typed-{i}")
    stored = ui_page.evaluate("() => Object.values(sessionStorage).join('|')")
    for i, (attrs, persisted) in enumerate(FIELDS):
        assert (f"typed-{i}" in stored) == persisted, (attrs, stored)
