"""The rail's GOALS card: what the person asked, as the engine keeps it, with each goal's state and
whether the reply declared itself final. It is read-only: a goal is changed by saying so."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conversation_page import set_status
from rsched.engine.goals import goals as goals_mod
from ui_helpers import start_conversation
from viewports import PHONE, WIDE

CARD = "[data-goals-card]"
HEAD = "[data-goals-final]"


def _goal(text: str, quote: str, *, status: str = "open", **over) -> dict:
    """One goal record, built by the engine's own constructor so a changed record shape fails here.
    """
    rec = goals_mod.blank(over.pop("gid", "b1"), text, quote,
                          source="conversation", heard=0, turn=1)
    rec["status"] = status
    rec.update(over)
    return rec


def _with_goals(ui, page, text: str, goals: list[dict], *, final: bool | None = None,
                state: str = "finished") -> str:
    """A conversation whose newest run carries `goals` (and `final`) in its status."""
    slug, _conv = start_conversation(ui, page, text)
    run_dir = ui.seed_run(slug, "20261105-090000", state, summary="did the thing",
                          home=ui.conversations)
    set_status(run_dir, goals=goals, **({} if final is None else {"final": final}))
    page.reload()
    return slug


def _token(page, name: str) -> str:
    """What `var(--name)` computes to in the page's current theme."""
    return page.evaluate("""(token) => { const p = document.createElement("span");
      p.style.color = `var(${token})`; document.body.append(p);
      const c = getComputedStyle(p).color; p.remove(); return c; }""", name)


def _mark_colour(page, gid: str) -> str:
    return page.evaluate(
        """(gid) => getComputedStyle(document.querySelector(
             `[data-goal="${gid}"] .goal-mark`)).color""", gid)


def test_the_card_shows_a_goal_open_met_and_dropped(ui, ui_page):
    """One line per goal in the engine's order, each with its id, its text and its own mark."""
    ui_page.set_viewport_size(WIDE)
    _with_goals(ui, ui_page, "Get the login test green and write it up.", [
        _goal("the login test passes ten runs in a row", "get the login test green",
              gid="b1", status="met", evidence="ten consecutive green runs on the branch"),
        _goal("the write-up lands in docs/login.md", "write it up", gid="b2"),
        _goal("the old harness is deleted", "and delete the old harness", gid="b3",
              status="dropped", dropped_by="leave the old harness alone for now"),
    ], final=False)

    card = ui_page.locator(CARD)
    expect(card).to_have_count(1)
    expect(ui_page.locator('.conv-view .rail-cap[data-rail="goals"]')).to_have_count(1)

    met = ui_page.locator('[data-goal="b1"]')
    expect(met).to_have_count(1)
    expect(met).to_contain_text("b1")
    expect(met).to_contain_text("the login test passes ten runs in a row")
    expect(met).to_contain_text("met")
    expect(met.locator(".goal-mark")).to_have_text("✓")

    openrow = ui_page.locator('[data-goal="b2"]')
    expect(openrow).to_have_count(1)
    expect(openrow).to_contain_text("the write-up lands in docs/login.md")
    expect(openrow.locator(".goal-mark")).to_have_text("○")

    dropped = ui_page.locator('[data-goal="b3"]')
    expect(dropped).to_have_count(1)
    expect(dropped).to_contain_text("the old harness is deleted")
    expect(dropped.locator(".goal-mark")).to_have_text("✗")


def test_the_met_evidence_and_the_persons_words_are_on_hover(ui, ui_page):
    """The line stays one line; the evidence and the words it was transcribed from are its title."""
    ui_page.set_viewport_size(WIDE)
    _with_goals(ui, ui_page, "Get the login test green.", [
        _goal("the login test passes ten runs in a row", "get the login test green",
              gid="b1", status="met", evidence="ten consecutive green runs on the branch"),
    ], final=True)

    line = ui_page.locator('[data-goal="b1"] .goal-line')
    expect(line).to_have_count(1)
    title = line.get_attribute("title")
    assert "ten consecutive green runs on the branch" in title, title
    assert "get the login test green" in title, title


def test_a_disputed_met_claim_shows_the_objection(ui, ui_page):
    """The verifier's objection is recorded even where the run's word stood, so the card says so
    rather than showing an unqualified ✓."""
    ui_page.set_viewport_size(WIDE)
    _with_goals(ui, ui_page, "Ship the fix.", [
        _goal("the fix is pushed", "ship the fix", gid="b1", status="met",
              evidence="pushed as 9f3c1a2",
              disputed="the summary names no live check after the push"),
    ], final=True)

    note = ui_page.locator('[data-goal="b1"] .goal-dispute')
    expect(note).to_have_count(1)
    expect(note).to_contain_text("the summary names no live check after the push")


def test_the_head_says_whether_the_newest_reply_was_final(ui, ui_page):
    """One line at the card's head, and it is the reply's OWN declaration: a hand-back counts
    what is still open, a final reply says so."""
    ui_page.set_viewport_size(WIDE)
    _with_goals(ui, ui_page, "Draft the release note.", [
        _goal("the release note is drafted", "draft the release note", gid="b1"),
        _goal("the changelog entry is written", "and the changelog entry", gid="b2"),
    ], final=False)
    head = ui_page.locator(HEAD)
    expect(head).to_have_count(1)
    expect(head).to_have_attribute("data-goals-final", "false")
    expect(head).to_contain_text("handed back — 2 open")

    _with_goals(ui, ui_page, "Draft the other release note.", [
        _goal("the release note is drafted", "draft the other release note", gid="b1",
              status="met", evidence="docs/release-0.1.md written and read back"),
    ], final=True)
    head = ui_page.locator(HEAD)
    expect(head).to_have_count(1)
    expect(head).to_have_attribute("data-goals-final", "true")
    expect(head).to_contain_text("final reply")


def test_a_conversation_with_no_goals_grows_no_section(ui, ui_page):
    """ABSENT and not hidden: a hidden caption would take the rail's first place."""
    ui_page.set_viewport_size(WIDE)
    _with_goals(ui, ui_page, "Just have a look at the logs.", [])
    expect(ui_page.locator('.conv-view .rail-cap[data-rail="goals"]')).to_have_count(0)
    expect(ui_page.locator(CARD)).to_have_count(0)
    expect(ui_page.locator(".conv-view .rail-cap").first).to_be_visible()
    expect(ui_page.locator(".conv-view .rail-cap", has_text="phases").first).to_be_visible()


def test_the_card_offers_no_way_to_change_a_goal(ui, ui_page):
    """The run is the scribe of the list, so nothing on the card can be pressed or typed into."""
    ui_page.set_viewport_size(WIDE)
    _with_goals(ui, ui_page, "Clean up the dataset.", [
        _goal("the duplicate rows are gone", "clean up the dataset", gid="b1"),
    ], final=False)
    card = ui_page.locator(CARD)
    expect(card).to_have_count(1)
    for control in ("button", "input", "select", "textarea", "a"):
        expect(card.locator(control)).to_have_count(0)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_each_mark_carries_its_own_state_colour_in_both_themes(ui, ui_page, theme):
    """Met, dropped and still owed wear three colours on either theme: in one ink, done and not done
    would look the same."""
    ui_page.add_init_script(f"localStorage.setItem('rsched_theme', {theme!r})")
    ui_page.set_viewport_size(WIDE)
    _with_goals(ui, ui_page, "Fix the importer and document it.", [
        _goal("the importer accepts the new header", "fix the importer", gid="b1",
              status="met", evidence="the new fixture parses"),
        _goal("the importer is documented", "and document it", gid="b2"),
        _goal("the old importer is removed", "and remove the old one", gid="b3",
              status="dropped", dropped_by="keep the old importer for now"),
    ], final=False)
    expect(ui_page.locator(CARD)).to_have_count(1)
    expect(ui_page.locator('[data-goal="b1"]')).to_have_count(1)

    marks = {gid: _mark_colour(ui_page, gid) for gid in ("b1", "b2", "b3")}
    assert marks["b1"] == _token(ui_page, "--ok"), marks
    assert marks["b2"] == _token(ui_page, "--summons"), marks
    assert marks["b3"] == _token(ui_page, "--err"), marks
    assert len(set(marks.values())) == 3, f"two states share one colour in {theme}: {marks}"


def test_the_card_fits_the_narrow_layout(ui, ui_page):
    """On a phone the rail is a block under the chat: every row stays inside the screen and its text
    wraps instead of being cut."""
    _with_goals(ui, ui_page, "Work out why the nightly job is slow and write it up.", [
        _goal("the slow step in the nightly job is named with a measurement",
              "work out why the nightly job is slow", gid="b1"),
        _goal("the finding is written up in docs/nightly.md", "and write it up", gid="b2"),
    ], final=False)
    ui_page.set_viewport_size(PHONE)
    card = ui_page.locator(CARD)
    expect(card).to_have_count(1)
    # Below 1100px the rail stacks in the page flow and closes, so it cannot come before the
    # chat (the rule tests/ui/shell/test_mobile_layout.py states for the run view's rail). A person
    # taps its summary; so does this.
    rail = ui_page.locator(".conv-view > .run-rail:not(.left)")
    assert rail.evaluate("e => e.open") is False, "the rail opens over the chat on a phone"
    rail.locator("> summary").click()
    expect(card).to_be_visible()
    expect(ui_page.locator('[data-goal="b1"]')).to_be_visible()

    for gid in ("b1", "b2"):
        box = ui_page.locator(f'[data-goal="{gid}"]').bounding_box()
        assert box, f"{gid} has no box on a phone"
        assert box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"] + 1, (gid, box)
    # the long text wrapped rather than overflowing its row
    overflow = ui_page.evaluate(
        """() => [...document.querySelectorAll("[data-goals-card] .goal-text")]
             .map((n) => n.scrollWidth - n.clientWidth)""")
    assert all(d <= 1 for d in overflow), f"a goal text is clipped on a phone: {overflow}"
