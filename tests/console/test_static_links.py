"""Every link to an item's card is built by `ref-links.refHref` — the one encoded address."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "static"
HAND_BUILT = re.compile(r"#/messages\?focus=\$\{")


def test_card_links_go_through_ref_href():
    offenders = [f"{p.relative_to(STATIC.parent)}:{src[:m.start()].count(chr(10)) + 1}"
                 for p in sorted(STATIC.rglob("*.js"))
                 if p.name != "ref-links.js"
                 for src in [p.read_text(encoding="utf-8")]
                 for m in HAND_BUILT.finditer(src)]
    assert not offenders, ("build an item-card link with refHref() from "
                           "components/ui/ref-links.js:\n" + "\n".join(offenders))
