"""Each fix the effective surface offers lands on the control that performs it: the page that
diagnoses a missing dependency hands the reader the panel that owns it."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from playwright.sync_api import expect

from helpers import write_util
from rsched.config import MachineConfig
from rsched.connections import store as oauth_store
from rsched.connections.store import Connection
from rsched.fleet import lanes
from rsched.secrets import store as secrets
from rsched.setup.remedies import REMEDIES
from surface_rows import (
    ABILITY,
    ACCEPT,
    CONTROL,
    FIX,
    MACHINES,
    SCHEDULE,
    SECRETS_SECTION,
    SWITCH,
    hold,
    hold_needs_shell,
    hold_remote_machines,
    lands_on,
    operable,
    settings_post,
    surface_row,
    wording,
)
from ui_helpers import GATE_ROW, seed_gate, seed_overhead, stored_config

FS_ROOTS = "#sec-fs-roots"
CONNECTIONS = "#sec-connections"

SCHED_FREQ = f"{SCHEDULE} + .panel div.row > select"          # the cadence select
SCHED_CLEAR = f"{SCHEDULE} + .panel [data-clear-cron]"

_STATIC = Path(__file__).resolve().parents[3] / "static"


def _rule(ui, slug: str, expects: dict) -> None:
    """A library rule with a soft edge: `expects:` is legal on a rule where `requires:` is not, so
    only this brings a `connection:` need to the surface."""
    meta = yaml.safe_dump({"effect": {"with": "binds the account the prose assumes",
                                      "without": "reaches the provider as nobody",
                                      "when": "the work runs as an account you own"},
                           "tags": ["test"], "expects": expects}, allow_unicode=True)
    (ui.server_cfg.rules_home / f"{slug}.md").write_text(
        f"---\n{meta}---\n# rule: {slug} — a fixture rule\n\nBind the account first.\n",
        encoding="utf-8")


def _orphan_row(entity: str) -> str:
    """The ability panel's row for a capability no held conduct doc requires. Addressed by the
    FULL entity id, class included, because `util:spawn` and `action:spawn` are two different
    things to hold — and carried by EVERY row of that card, the ones this panel cannot act on
    included, so a reader who arrives always lands on something that says where the act lives.
    """
    return f'[data-orphan="{entity}"]'


def _drop_control(page, entity: str):
    """The button that switches that capability off. abilities/orphans.js stamps it ONLY where
    pressing it does something real, which is what makes its absence an assertable claim rather than a
    guess about markup.
    """
    return page.locator(f'[data-drop="{entity}"]')


# ---- the binding: every kind the console renders lands on a control that performs it --------
# One row per `fix` kind: the state that makes the server emit it, the ONE control. `landing` is
# plain CSS (the flash and viewport check use `document.querySelector`); `control` a locator, so
# it may name a label. A kind nothing can perform carries neither: prose, not a dead link.


@dataclass(frozen=True)
class Case:
    kind: str                                   # the server's `fix.kind` — the shared vocabulary
    entity: str                                 # the surface row it rides
    seed: Callable[[object, object], None]      # the routine state that produces that row
    control: Callable[[object], object] | None  # what performs the act, or None for prose
    landing: str = ""                           # plain CSS proving the reader arrived
    route: str = ""                             # the hash route an off-page fix travels to
    arrive: str = ""                            # plain CSS that must exist once it lands


def _seed_cover_or_drop(ui, mp) -> None:
    write_util(ui.server_cfg, "poster")
    hold(ui, capabilities={"utils": ["poster"]})


def _seed_grant(ui, mp) -> None:
    secrets.set_secret("UI_FIX_TOKEN", "v")
    write_util(ui.server_cfg, "poster", secrets="UI_FIX_TOKEN")
    hold(ui, capabilities={"utils": ["poster"]})


def _seed_add_secret(ui, mp) -> None:
    write_util(ui.server_cfg, "poster", secrets="UI_FIX_TOKEN")
    hold(ui, capabilities={"utils": ["poster"]})


def _seed_add_root(ui, mp) -> None:
    write_util(ui.server_cfg, "store", fs="rw /srv/fix-store")
    hold(ui, capabilities={"utils": ["store"]})


def _seed_bind_machine(ui, mp) -> None:
    mac = MachineConfig(host="10.0.0.9", user="rsched", description="RTX 4090", tags=["gpu"])
    mac.name = "gpu-box"
    # A catalog with a box in it: an EMPTY catalog is the one state where the Machines panel
    # honestly has nothing to bind, which the row's own effect line says out loud.
    ui.server_cfg.machines = {"gpu-box": mac}
    hold_remote_machines(ui)


def _seed_bind_connection(ui, mp) -> None:
    mp.setattr(oauth_store, "connections_path", lambda: ui.tmp / "connections.json")
    oauth_store.set_connection(Connection(provider="notion", account="acme", access_token="AT"))
    _rule(ui, "fixture-connection", {"connection": ["notion"]})
    hold(ui, rules=["fixture-connection"])


def _seed_install_util(ui, mp) -> None:
    hold(ui, capabilities={"utils": ["ghost-util"]})


def _seed_set_schedule(ui, mp) -> None:
    hold(ui, schedule={"cron": "", "tz": "Europe/Berlin"})


def _seed_lane_schedule(ui, mp) -> None:
    lanes.create(ui.routines, name="Nightly", members=[{"slug": "uir"}], cron="0 3 * * *")
    hold(ui)


def _seed_fix_phase(ui, mp) -> None:
    hold(ui)
    ui.seed_run("uir", "20260901-070000", "done", summary="done")


def _seed_use_api(ui, mp) -> None:
    hold(ui)
    script = ui.routine_dir("uir") / "scripts" / "outcome.py"
    script.write_text(script.read_text(encoding="utf-8")
                      + "\nfrom rsched.config.base import DEFAULT_RULES\n", encoding="utf-8")


def _write_root_add(page):
    """The add control in the WRITE half of the roots editor — addressed by the label beside it,
    because the two editors are the same component twice."""
    return page.locator(f"{FS_ROOTS} + .panel .field").filter(
        has_text="write roots").locator("button")


def _needed_secret_set(page):
    """Settings → Secrets lists what the installed utils declare; the row for an unset one
    carries the control that sets it."""
    return page.locator("tr").filter(
        has=page.locator('[data-secret-status="UI_FIX_TOKEN"]')).locator("button")


CASES = (
    Case("switch_on", "permission:needs-shell", lambda ui, _: hold_needs_shell(ui),
         landing=ABILITY, control=lambda p: p.locator(SWITCH)),
    Case("cover_or_drop", "util:poster", _seed_cover_or_drop,
         landing=_orphan_row("util:poster"),
         control=lambda p: _drop_control(p, "util:poster")),
    Case("grant", "secret:UI_FIX_TOKEN", _seed_grant,
         landing='[data-secret-row="UI_FIX_TOKEN"]',
         control=lambda p: p.locator('[data-secret-row="UI_FIX_TOKEN"] select')),
    Case("add_secret", "secret:UI_FIX_TOKEN", _seed_add_secret,
         route="#/settings?section=secrets", arrive=SECRETS_SECTION,
         control=_needed_secret_set),
    Case("add_root", "fs-write:/srv/fix-store", _seed_add_root,
         landing=FS_ROOTS, control=_write_root_add),
    Case("bind_machine", "machine:*", _seed_bind_machine,
         landing=MACHINES,
         control=lambda p: p.locator(
             f'{MACHINES} + .panel label:has-text("gpu-box") input[type=checkbox]')),
    Case("bind_connection", "connection:notion", _seed_bind_connection,
         landing=f'{CONNECTIONS} + .panel [data-conn-row="notion"]',
         control=lambda p: p.locator(f'{CONNECTIONS} + .panel [data-conn-row="notion"] select')),
    # A util the library does not have is written by a RUN, never by hand — so the half of this
    # offer a person can perform is switching it off, which is on this page.
    Case("install_util", "util:ghost-util", _seed_install_util,
         landing=_orphan_row("util:ghost-util"),
         control=lambda p: _drop_control(p, "util:ghost-util")),
    Case("set_schedule", "schedule:none", _seed_set_schedule,
         landing=SCHEDULE, control=lambda p: p.locator(SCHED_FREQ)),
    # The cadence select is the LANE's here, so it is disabled by design; the act this row names
    # is clearing the cron the lane overrides, which needs a control of its own.
    Case("lane_schedule", "schedule:cron", _seed_lane_schedule,
         landing=SCHED_CLEAR, control=lambda p: p.locator(SCHED_CLEAR)),
    # Nothing on any page records a phase — the recipe does, at its next run. Words, no link.
    Case("fix_phase", "state:phase", _seed_fix_phase, control=None),
    Case("declare_outcome", "recipe:outcome", lambda ui, _: hold(ui, outcome=None),
         control=None),
    Case("revise_recipe", "recipe:overhead", lambda ui, _: seed_overhead(ui), control=None),
    Case("edit_gate", "gate:queue", lambda ui, _: seed_gate(ui), landing=GATE_ROW,
         control=lambda p: p.locator(f"{GATE_ROW} button.danger")),
    Case("use_api", "script:outcome", _seed_use_api, control=None),
)


def _console_fix_kinds() -> set[str]:
    """The kind vocabulary the console can render, read off the map that owns it."""
    src = (_STATIC / "views" / "routine" / "remedies.js").read_text(encoding="utf-8")
    block = re.search(r"^const FIX = \{$(.+?)^\};$", src, re.DOTALL | re.MULTILINE)
    assert block, "remedies.js no longer declares the FIX map as `const FIX = {` … `};`"
    kinds = set(re.findall(r"^  (\w+): \(", block.group(1), re.MULTILINE))
    assert kinds, "no kinds parsed from the FIX map — keep one key per line, indented two spaces"
    return kinds


def test_no_fix_kind_reaches_the_console_without_a_case_here():
    """Every kind the server emits and the console words has a case below, which is the only place
    that asks whether the panel it lands on can perform the act; the two vocabularies are one set.
    """
    console = _console_fix_kinds()
    covered = {c.kind for c in CASES}
    assert console == covered, (
        "every kind the console renders needs a case naming the control that performs it — "
        f"unexercised: {sorted(console - covered)}; gone from the console: "
        f"{sorted(covered - console)}")
    # …and the two audiences say the same set of things. A kind the CLI words and the console
    # ignores is a remedy an operator gets on a terminal and not on the page that owns the dial.
    served = {k.split(":")[0] for k in REMEDIES}     # `:any` is one kind's wording, not a kind
    assert console == served, (
        "the console and setup/remedies.py disagree about the fix vocabulary — "
        f"console only: {sorted(console - served)}; remedies only: {sorted(served - console)}")


@pytest.mark.parametrize("case", CASES, ids=[c.kind for c in CASES])
def test_every_fix_kind_lands_on_a_control_that_can_perform_it(ui, ui_page, monkeypatch, case):
    """One row, one act, one control that is there and operable."""
    case.seed(ui, monkeypatch)
    row = surface_row(ui_page, ui, case.entity)
    offer = row.locator(FIX)
    expect(offer).to_have_count(1)
    expect(offer).to_have_attribute("data-fix", case.kind)

    if case.control is None:
        # Prose, deliberately: an act with no control anywhere is stated, never linked.
        expect(row.locator(CONTROL)).to_have_count(0)
        expect(offer.locator(".fix-act")).to_have_count(1)
        assert wording(offer).strip(), f"{case.kind} renders an empty offer"
        return

    control = row.locator(CONTROL).first
    # read before the press: a fix that travels leaves the page, taking the node with it
    act = wording(control)
    if case.route:
        base = case.route.split("?")[0]
        expect(control).to_have_attribute("href", case.route)
        assert base.lstrip("#/") in act.lower(), (
            f"a fix that leaves the page has to say where it goes: {act!r}")
        control.click()
        ui_page.wait_for_function("(h) => location.hash.startsWith(h)", arg=base)
        ui_page.wait_for_selector(case.arrive)
    else:
        ui_page.wait_for_selector(case.landing, state="attached")
        flash = lands_on(ui_page, control, case.landing)
        assert flash["on"] or flash["around"], (
            f"{case.kind} flashed something unrelated to its control: {flash['classes']}")
    operable(case.control(ui_page), f"{case.kind} — {act}")


def test_a_capability_this_routine_owns_can_be_switched_off_where_the_row_says(ui, ui_page):
    """`cover_or_drop` offers to switch a capability off, so the panel it lands on has the button
    that does it and the accept carries the change: the server's own floor would drop it too, but
    says nothing."""
    write_util(ui.server_cfg, "poster")
    hold(ui, capabilities={"utils": ["poster"]})

    row = surface_row(ui_page, ui, "util:poster")
    expect(row.locator(".setup-sev")).to_have_text("note")
    expect(row.locator(FIX)).to_have_attribute("data-fix", "cover_or_drop")
    lands_on(ui_page, row.locator(CONTROL).first, _orphan_row("util:poster"))

    drop = _drop_control(ui_page, "util:poster")
    operable(drop, "drop a capability no held doc requires")
    drop.click()
    with ui_page.expect_request(settings_post) as sent:
        ui_page.locator(ACCEPT).click()
    caps = sent.value.post_data_json["changes"]["capabilities"]
    assert "poster" not in (caps.get("utils") or []), (
        f"the press changed nothing the accept carried: {caps}")
    expect(ui_page.locator("#toast:not([hidden])")).to_contain_text("accepted")
    assert "poster" not in (stored_config(ui)["capabilities"].get("utils") or [])


def test_a_missing_util_offers_the_half_a_person_can_perform(ui, ui_page):
    """Only a run writes a util, so the row says that in words and links to the half a person can
    do, which is to stop holding it; the Library page cannot author one."""
    hold(ui, capabilities={"utils": ["ghost-util"]})

    row = surface_row(ui_page, ui, "util:ghost-util")
    expect(row.locator(".setup-sev")).to_have_text("fails")
    offer = row.locator(FIX)
    expect(offer).to_have_attribute("data-fix", "install_util")
    # nothing here travels: the Library cannot author a util, so no control claims it can
    expect(row.locator(".fix-link.fix-away")).to_have_count(0)
    expect(row.locator(CONTROL)).to_have_count(1)
    assert "run" in offer.inner_text().lower(), (
        f"the offer does not say who writes the util: {offer.inner_text()!r}")

    lands_on(ui_page, row.locator(CONTROL), _orphan_row("util:ghost-util"))
    operable(_drop_control(ui_page, "util:ghost-util"), "stop holding a util nothing can write")


def test_a_lane_suppressed_cron_can_actually_be_cleared(ui, ui_page):
    """In a scheduled lane the cadence select offers no cadence, so the stale cron the row
    complains of has a control of its own, and the file shows the act."""
    lanes.create(ui.routines, name="Nightly", members=[{"slug": "uir"}], cron="0 3 * * *")
    hold(ui)

    row = surface_row(ui_page, ui, "schedule:cron")
    lands_on(ui_page, row.locator(CONTROL).first, SCHED_CLEAR)
    # The state the row is complaining of: the lane owns the cadence, so the select offers no
    # cadence to pick — only "Lane managed" plus the Disabled escape, which switches the
    # routine off WITHOUT rewriting the cron the lane suppresses. It is therefore not
    # `disabled` as an element; what makes the cron unclearable from here is the absent cadence.
    freq = ui_page.locator(SCHED_FREQ)
    expect(freq).to_have_value("lane-managed")
    assert sorted(freq.locator("option").all_text_contents()) == ["Disabled", "Lane managed"], (
        "a lane member's cadence select must offer only the lane-managed state and the "
        f"Disabled escape: {freq.locator('option').all_text_contents()}")

    clear = ui_page.locator(SCHED_CLEAR)
    operable(clear, "clear a cron the lane suppresses")
    clear.click()
    expect(ui_page.locator("#toast:not([hidden])")).to_contain_text("cleared")
    assert not (stored_config(ui).get("schedule") or {}).get("cron"), (
        f"the cron the lane overrides is still in the file: {stored_config(ui).get('schedule')}")
