"""The console over a machine whose broker is real and whose hypervisor and guest are not
(`machine_builders`): the routines that use it, and one read of its state."""

from __future__ import annotations

import re

import yaml

from screens import DEAD_SCREEN
from ui_helpers import round_trip

STATE = re.compile(r"/api/machine$")


def use_machine(ui, slug: str, *, home: str = "routines", screen: bool = True,
                isolation: str = "landlock") -> None:
    """A routine or conversation with a screen in the machine, or its commands there, or both; and a
    console that knows where screens are served from."""
    ui.server_cfg.machine_view_url = DEAD_SCREEN
    folder = ui.tmp / home / slug
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "routine.yaml"
    raw = yaml.safe_load(path.read_text()) if path.exists() else {"slug": slug, "name": slug}
    path.write_text(yaml.safe_dump({**raw, "isolation": isolation,
                                    "permissions": ["desktop-sessions"] if screen else []}))


def poll(page) -> None:
    """One read of the state, as the console makes when its tab comes back to the front, and what
    the page drew of it."""
    with page.expect_response(STATE):
        page.evaluate("() => { document.dispatchEvent(new Event('visibilitychange')); }")
    round_trip(page)
