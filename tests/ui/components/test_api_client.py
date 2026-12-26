"""The console's one way to call the daemon tells a caller's mistake and a refusal in words."""

from __future__ import annotations

TOLD = """() => import('/static/data/api.js').then((m) => ({
  text: m.detailMessage('keep_runs must be a positive integer'),
  one: m.detailMessage([{loc: ['body', 'rules'], msg: 'extra fields not permitted',
                         type: 'extra_forbidden'}]),
  several: m.detailMessage([{loc: ['body', 'a'], msg: 'bad a'}, {loc: ['body', 'b'], msg: 'bad b'}]),
  words: m.detailMessage(['just a string']),
  nothing: m.detailMessage(undefined) }))"""

SENT = """() => import('/static/data/api.js').then(async (m) => {
  const refused = async (body) => {
    try { await m.api('/api/status', {method: 'POST', body}); return null; }
    catch (e) { return e.message; }
  };
  return { object: await refused(JSON.stringify({text: 'hi'})),
           array: await refused(JSON.stringify([1, 2])),
           text: await refused('just a string') };
})"""


def _evaluate(ui, page, script: str):
    page.goto(ui.url)
    page.wait_for_selector(".topbar")
    return page.evaluate(script)


def test_a_refusal_reads_as_one_line_in_every_shape_it_comes_in(ui, ui_page):
    """A refused field arrives as a list of records, which a person must not see as "[object
    Object]": each is its field and what is wrong with it."""
    assert _evaluate(ui, ui_page, TOLD) == {
        "text": "keep_runs must be a positive integer",
        "one": "rules: extra fields not permitted",
        "several": "a: bad a; b: bad b", "words": "just a string", "nothing": ""}


def test_a_body_the_caller_already_serialized_is_refused(ui, ui_page):
    """The client serializes, so such a body would arrive as one string and be stored as that. A
    plain string is a value like any other, and goes out: what refuses that one is the daemon."""
    refused = _evaluate(ui, ui_page, SENT)
    for shape in ("object", "array"):
        assert "already" in refused[shape].lower() and "api()" in refused[shape], refused
    assert not (refused["text"] or "").startswith("api() serializes"), refused
