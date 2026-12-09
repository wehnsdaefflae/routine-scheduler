"""The A2UI renderer's browser harness: every layer imported the way a view imports it, a page
that has them loaded, and a driver that runs a body against them."""

from __future__ import annotations

#: Every layer imported the way a view imports them: the widget modules register themselves into
#: the core's registry at import time, so importing them IS the renderer's configuration.
HARNESS = """
    const surface = await import('/static/a2ui/surface.js');
    const render = await import('/static/a2ui/render.js');
    await import('/static/a2ui/widgets-layout.js');
    await import('/static/a2ui/widgets-input.js');
    window.__a2 = {...surface, ...render};
    window.__store = new surface.SurfaceStore();
    window.__events = [];
    window.__host = document.createElement('div');
    window.__host.id = 'a2-test-host';
    document.body.append(window.__host);
    window.__mount = (id) => render.mountSurface(window.__host, window.__store, id,
        {onEvent: (e) => window.__events.push(e)});
"""


#: The Basic Catalog's own id, as the spec publishes it — the surface default in every case here.
BASIC = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json"


def drive(page, body: str):
    """Run `body` in the page with every layer imported, and bring its result back as JSON."""
    return page.evaluate(f"async () => {{{HARNESS}\n{body}}}")


def a2ui_page(ui, ui_page):
    """A signed-in console page, ready to import the modules — they are served from `static/`, so
    they load exactly as a user's browser loads them.

    A BUILDER rather than a fixture, which is this repo's own answer to the same problem
    `tests/test_backup_snapshots.py` states for `share_root`: the sibling module needs the same
    setup, and IMPORTING a fixture makes every test that takes it read as a redefinition (ruff
    F811). A plain function is imported without that cost.
    """
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    return ui_page
