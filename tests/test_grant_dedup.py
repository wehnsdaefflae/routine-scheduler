"""A capability granted twice is stored ONCE — and the surfaces that iterate it say it once. Both live cases came from the access-request path: the same request answered "allowed permanently" on separate runs, where every grant appends to whatever is already there. Enforcement never saw it because it reads the mapping through a set; what it reached was the permissions panel, which emitted one "uncovered capability" note per copy."""
from __future__ import annotations

from grant_builders import AUTHORING, COMMUNICATION, _lib
from rsched.config import load_routine
from rsched.permissions.capabilities import floor_capabilities
from rsched.permissions.declarations import read_library_requires


def test_floor_stores_a_twice_granted_capability_once(tmp_path):
    """The floor is the one gate every capability write passes, so dedup happens there."""
    home = _lib(tmp_path, {"util-authoring": AUTHORING, "messaging-discord": COMMUNICATION})
    lib = read_library_requires(home)
    # exactly what the append path produces when the same grant is answered three times
    appended = {"actions": ["write_util", "write_util"],
                "utils": ["discord", "discord", "discord"]}
    floored = floor_capabilities(["util-authoring", "messaging-discord"], lib, appended)
    assert floored["utils"] == ["discord"], floored["utils"]
    assert floored["actions"] == ["write_util"], floored["actions"]


def test_floor_keeps_first_seen_order_while_deduping(tmp_path):
    """Dedup must not reorder a mapping: these lists are read by eye on the permissions page."""
    home = _lib(tmp_path, {"util-authoring": AUTHORING, "messaging-discord": COMMUNICATION})
    lib = read_library_requires(home)
    caps = {"utils": ["discord", "discord"], "actions": ["write_util"]}
    assert floor_capabilities(["util-authoring", "messaging-discord"], lib, caps)["utils"] == [
        "discord"]


def test_a_duplicated_grant_yields_one_panel_note(tmp_path):
    """The harm, at the surface it was measured on: one util, one uncovered note, one button."""
    from rsched.setup.surface_caps import _uncovered_nodes

    routine = tmp_path / "dupes"
    routine.mkdir()
    (routine / "main.md").write_text("# a routine\n\nDo the thing.\n")
    (routine / "routine.yaml").write_text(
        "name: Dupes\n"
        "instruction_file: main.md\n"
        "schedule: {frequency: daily, hour: 3, minute: 0}\n"
        "capabilities:\n"
        "  utils:\n"
        "  - browser-session\n"
        "  - browser-session\n"
        "  - browser-session\n")
    cfg, _ = load_routine(routine)
    nodes = _uncovered_nodes(cfg, {})
    entities = [n["id"] for n in nodes]
    assert entities == ["util:browser-session"], entities
