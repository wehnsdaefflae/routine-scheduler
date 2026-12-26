"""Calls no console module makes by hand, because one place in `static/` makes them safely: a DOM
child call given a bare `null`, an item link's address, and web storage."""

from __future__ import annotations

import re

from class_survey import js_code
from tree_index import static_texts

CHILD_CALL = re.compile(r"\.(?:append|replaceChildren|prepend)\(")
BARE_NULL = re.compile(r"(?:^|,)\s*null\s*(?:,|$)|:\s*null\s*(?:,|$)")


def _call_args(src: str, start: int) -> str:
    """The text between the call's parens, with every NESTED bracket group blanked out — so a
    `: null` inside an `el(...)` child list (which el filters, legitimately) is not read as a
    top-level argument."""
    depth, out = 1, []
    i = start
    while i < len(src) and depth:
        ch = src[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                break
        out.append(" " if depth > 1 else ch)
        i += 1
    return "".join(out)


def null_children(src: str) -> list[int]:
    """The line of each child call in `src` that is handed a bare null."""
    return [src[:m.end()].count("\n") + 1 for m in CHILD_CALL.finditer(src)
            if BARE_NULL.search(_call_args(src, m.end()))]


def _lines(pattern: str, src: str) -> list[int]:
    return [src[:m.start()].count("\n") + 1 for m in re.finditer(pattern, src)]


def _offenders(found, *, but: str = "") -> list[str]:
    return [f"static/{rel}:{line}" for rel, src in static_texts(".js").items() if rel != but
            for line in found(src)]


def test_no_bare_null_argument_to_a_dom_child_call():
    """append/replaceChildren/prepend write a null argument on the page as the word "null"; `el()`
    filters null children, these do not."""
    offenders = _offenders(null_children)
    assert not offenders, ("spread a filtered array instead — host.append(...[a, cond ? b : null]"
                           ".filter(Boolean)):\n" + "\n".join(offenders))


def test_card_links_go_through_ref_href():
    """The address of an item's card is encoded in one place."""
    offenders = _offenders(lambda src: _lines(r"#/messages\?focus=\$\{", src),
                           but="components/ui/ref-links.js")
    assert not offenders, ("build an item-card link with refHref() from "
                           "components/ui/ref-links.js:\n" + "\n".join(offenders))


def test_no_bare_web_storage_call():
    """util.js's `storage` and `session` survive a browser that refuses site data."""
    offenders = _offenders(
        lambda src: _lines(r"\b(?:localStorage|sessionStorage)\s*\.", js_code(src)),
        but="lib/util.js")
    assert not offenders, ("use storage / session from static/lib/util.js:\n"
                           + "\n".join(offenders))


def test_only_a_top_level_null_is_an_argument():
    """A null inside a nested call is that call's to filter, and a ternary's is still bare."""
    src = 'a.append(el("p", null), b);\nc.append(x ? y : null);\nd.replaceChildren(null, z);\n'
    assert null_children(src) == [2, 3]
