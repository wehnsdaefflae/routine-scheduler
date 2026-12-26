"""Every item id in the console's prose is a link to its item and says what the item is
(components/ui/ref-links.js). In general prose only an id the index holds is linked, because a bare
`D1` or `F5` there is ordinary text far more often than an item."""

from __future__ import annotations

import pytest

#: The ids the index knows, given to it through the store's own seam for tests.
TITLES = {"D306": "conversation branches: a UI people can find and use",
          "D307b": "playbooks reachable where a conversation ends",
          "F557b": "the second half of a split finding"}


@pytest.fixture
def refs_page(ui, ui_page):
    """A signed-in page whose index holds TITLES."""
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    _index(ui_page, TITLES)
    return ui_page


def _index(page, titles: dict[str, str]) -> None:
    page.evaluate("""async (titles) => {
        (await import('/static/data/ref-titles.js')).__seed(titles); }""", titles)


#: What one node holds: its links and its whole text.
READ = """(node) => ({ text: node.textContent,
    links: [...node.querySelectorAll('a.ref-link')].map((a) => ({ ref: a.dataset.ref,
        href: a.getAttribute('href'), text: a.textContent, title: a.title })) })"""


def _prose(page, fn: str, text: str) -> dict:
    """`text` as the console renders prose: `mdInline` for a narration, `md` for a whole text."""
    return page.evaluate(f"""async ([fn, text]) => {{
        const prose = await import('/static/components/ui/prose.js');
        return ({READ})(prose[fn](text)); }}""", [fn, text])


def _linked(page, fn: str, text: str) -> dict:
    """A node of plain `text` after the linker `fn` of the maintenance record passed over it."""
    return page.evaluate(f"""async ([fn, text]) => {{
        const links = await import('/static/components/ui/ref-links.js');
        const box = document.createElement('div');
        box.textContent = text;
        links[fn](box);
        return ({READ})(box); }}""", [fn, text])


@pytest.mark.parametrize(("fn", "text", "refs"), [
    ("mdInline", "Creating D307b's worktree while I build D306.", ["D307b", "D306"]),
    ("md", "**Work:** shipped D306, and D307b is next.", ["D306", "D307b"]),
    ("md", "The branch is `audit/D306` and the item is D306.", ["D306"]),
    ("mdInline", "The D1 grade and the F5 key are not items.", []),
], ids=["narration", "summary", "code-is-literal", "unknown-ids"])
def test_prose_links_the_ids_the_index_knows(refs_page, fn, text, refs):
    """Both renderers do, since a surface uses one or the other. An id in code is a path or a
    branch name to copy exactly, and one the index lacks would be a dead link."""
    out = _prose(refs_page, fn, text)
    assert [(link["ref"], link["href"]) for link in out["links"]] == [
        (ref, f"#/messages?focus={ref}") for ref in refs]
    if not refs:
        assert out["text"] == text


def test_a_letter_suffix_is_part_of_the_id(refs_page):
    """Without it the link would name another item and leave a stray letter behind."""
    out = _prose(refs_page, "mdInline", "F557b is the second half.")
    [link] = out["links"]
    assert (link["ref"], link["text"][:5]) == ("F557b", "F557b")
    assert out["text"].replace(link["text"], "F557b") == "F557b is the second half."


def test_prose_with_no_known_id_keeps_its_own_text_node(refs_page):
    """The SAME node, not an equal one: a replaced node drops the selection of a reader who is
    copying it."""
    kept = refs_page.evaluate("""async () => {
        const md = await import('/static/lib/md.js');
        const refs = await import('/static/components/ui/ref-links.js');
        const node = md.mdInline('The D1 grade and the F5 key are not items.');
        const before = node.firstChild;
        refs.linkifyKnownRefs(node);
        return node.firstChild === before;
    }""")
    assert kept is True


def test_the_records_own_prose_links_every_id_of_any_length(refs_page):
    """There a token of that shape is an item, known to the index or not, and nothing else is
    rewritten."""
    text = "see R10423, F7 and D123456 — not X99"
    out = _linked(refs_page, "linkifyRefs", text)
    assert [(link["text"], link["href"]) for link in out["links"]] == [
        (ref, f"#/messages?focus={ref}") for ref in ("R10423", "F7", "D123456")]
    assert out["text"] == text
    assert refs_page.evaluate("""async () =>
        (await import('/static/components/ui/ref-links.js')).refHref('R1&x')""") == (
            "#/messages?focus=R1%26x")


def test_the_report_only_pass_links_reports_and_leaves_the_rest_as_text(refs_page):
    """An `R` with a number collides with nothing, so a surface outside the record links those
    alone, unknown ones included."""
    text = "R4232 folds D14 and F63 — see R7 too"
    out = _linked(refs_page, "linkifyReportRefs", text)
    assert [link["ref"] for link in out["links"]] == ["R4232", "R7"]
    assert out["text"] == text


def test_a_link_says_what_the_item_is(refs_page):
    """The id alone would send the reader to another page to learn the subject. One too long for a
    sentence is clipped in the text and whole in the tooltip; an unknown id stands bare."""
    _index(refs_page, {"R4242": "the Decisions page is an inbox sorted by urgency",
                       "F99": "x" * 200})
    known, long, unknown = _linked(refs_page, "linkifyRefs", "see R4242, F99 and R7777")["links"]
    assert known["text"] == "R4242 — the Decisions page is an inbox sorted by urgency"
    assert known["title"].startswith("R4242: the Decisions page is an inbox")
    assert long["text"].startswith("F99 — ")
    assert long["text"].endswith("…")
    assert len(long["text"]) < 90
    assert "x" * 200 in long["title"]
    assert unknown["text"] == "R7777"
