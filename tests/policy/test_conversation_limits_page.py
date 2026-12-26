"""The console source of a conversation's limits: what its header saves, what its composer shows,
and the one ladder component both pages mount. What a PATCH body omits is not visible on a page.
"""

from __future__ import annotations

from pathlib import Path

_VIEW = Path(__file__).resolve().parents[2] / "static" / "views" / "conversations"
_MODEL_LINE = _VIEW / "model-line.js"
_SETTINGS = _VIEW / "settings-panel.js"
_NEW = _VIEW / "new-settings.js"


def test_the_header_editor_sends_every_ceiling_it_shows():
    """An input whose key the save body leaves out is edited and silently discarded."""
    source = _SETTINGS.read_text(encoding="utf-8")
    body = source[source.index("saveBudgets.onclick"):source.index("const budgetField")]
    for key in ("max_turns", "max_wall_clock_min", "max_total_tokens", "max_cost",
                "ask_timeout_min"):
        assert key in body, f"the header's save body does not carry {key}"


def test_the_ask_timeout_is_never_lifted_by_a_blank_field():
    """Every other ceiling reads `+input.value || -1`, where -1 means unlimited and a blank field
    therefore means "no ceiling". For `ask_timeout_min` that reading is wrong in a way that would
    be invisible: an unlimited wait is exactly what a stated default exists to end, so a blank
    field keeps the server's value instead of lifting the bound.
    """
    source = _SETTINGS.read_text(encoding="utf-8")
    assert "ask_timeout_min: +askIn.value || -1" not in source
    assert "+askIn.value > 0 ? { ask_timeout_min" in source


def test_the_composer_shows_both_fields_with_the_servers_own_defaults():
    """A placeholder read off `/api/conversations/defaults` is how the composer says what happens
    if you leave a field blank. Pinned so a new ceiling cannot be added as an input with no
    default shown — which reads as "no ceiling" to anyone looking at it.
    """
    source = _NEW.read_text(encoding="utf-8")
    table = source[source.index("const BUDGETS = ["):source.index("];")]
    # each is a row of the table, with the label it is rendered under
    assert '{ name: "max_cost", label: "$ / reply"' in table
    assert '{ name: "ask_timeout_min", label: "ask timeout (min)"' in table
    # and every row is rendered, shows its default and is submitted under its own name
    fields = source[source.index("function budgetFields"):source.index("export function")]
    assert "const inputs = BUDGETS.map(" in fields and "labelled(BUDGETS[i].label" in fields
    assert "input.placeholder = " in fields
    assert "form.append(name, input.value.trim())" in fields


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
    drift from those floors, which one component rules out.
    """
    source = _SETTINGS.read_text(encoding="utf-8")
    assert "settings/ladder.js" in source, "the header does not import the ladder component"
    assert "ladderPanel" in source, "the header does not mount the ladder panel"
    panel = (_VIEW.parents[1] / "components" / "settings" / "ladder.js").read_text(
        encoding="utf-8")
    body = panel[panel.index("export function ladderPanel"):]
    assert "ladderSwitch(" in body and "ladderIntervals(" in body, \
        "ladderPanel reimplements the controls instead of composing them"
