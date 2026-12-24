"""Where a report's `detail` is cut, and where it is kept whole (D177 / F660)."""

from __future__ import annotations

import json

from helpers import bare_routine
from report_loops import _loop, _rows
from rsched.engine.actions.admin_handlers import handle_report
from rsched.engine.observations.observations import format_observation
from rsched.messages.reports.report_detail import DETAIL_MAX, clip_detail


def test_the_dropped_count_does_not_depend_on_knowing_the_row_id():
    """The filer's observation measures its clip BEFORE the id is minted (the id is assigned
    under the ledger lock), so the marker's width is reserved against a placeholder. If a
    shorter real id bought back characters, the figure in the observation and the figure in
    the delivered message would disagree — which is the exact defect F660's fix removed."""
    detail = "y" * (DETAIL_MAX * 2)
    assert clip_detail(detail)[1] == clip_detail(detail, "R1")[1]
    assert clip_detail(detail, "R1")[0].endswith("]")
    assert "R1" in clip_detail(detail, "R1")[0]


def test_the_name_every_caller_knows_still_resolves():
    """`reports.clip_detail` / `reports.DETAIL_MAX` are what the engine and the docs name, and
    D177 moved the code to `report_detail`. The re-export is load-bearing: `admin_handlers`
    calls `reports.clip_detail` to measure the filer's warning."""
    from rsched.messages.reports import report_detail, reports

    assert reports.clip_detail is report_detail.clip_detail
    assert reports.DETAIL_MAX == report_detail.DETAIL_MAX == DETAIL_MAX
    assert reports.TRUNCATION_NOTE is report_detail.TRUNCATION_NOTE


def test_an_over_long_detail_says_it_was_cut_everywhere_it_lands(tmp_path):
    """F660: a `detail` past DETAIL_MAX was sliced bare — no marker in the text, no word to
    the filer — so a truncated report was indistinguishable from a complete one.
    """
    loop, home = _loop(tmp_path, slug="self-audit")
    target = bare_routine(home, "routine-improver")
    tail = "THE QUESTION BACK TO YOU"
    detail = ("x" * DETAIL_MAX) + " " + tail
    kept, dropped = clip_detail(detail, "R1")
    assert dropped >= len(tail)                      # the tail is cut from the DELIVERY

    obs = handle_report(loop, {"target": "routine-improver", "title": "long", "detail": detail})

    row = _rows(home)[0]
    # D177: the LEDGER ROW keeps it whole — the ledger is cheap disk, the prompt is not, and
    # R2436's lost question is exactly what has to stay recoverable
    assert row["detail"] == detail
    assert tail in row["detail"]
    delivered = json.loads((target / "inbox" / "msg-rep-R1.json").read_text(encoding="utf-8"))
    assert delivered["text"].count(kept) == 1        # the DELIVERY is the clipped text
    assert tail not in delivered["text"]             # ... and the tail does not ride the prompt
    assert "TRUNCATED" in delivered["text"].upper()  # never silently
    assert "R1" in delivered["text"]                 # and it names the row holding the rest
    assert str(dropped) in delivered["text"]
    # the delivery carries LESS of the detail than the row does — compared on the detail
    # itself, since delivered["text"] also wraps it in the message head and the title
    assert len(kept) < len(row["detail"])

    # the filer learns it IN the observation, with the SAME figure the delivery states, while
    # it can still act — a count that disagreed with the message would be its own defect
    rendered = format_observation(obs)
    assert "truncated" in rendered.lower() and str(dropped) in rendered
    # …and is told the engine already handled it (P3): the delivered copy points the reader at
    # the whole row, so nothing needs re-filing — "re-file it as a short follow-up" had runs
    # spending a turn and a second ledger row on a clipped tail
    assert "Nothing needs re-filing" in rendered and "re-file it" not in rendered
    # the delivered marker names only a route that exists (`rsched items` never did)
    assert "rsched items" not in delivered["text"] and ".control/reports.jsonl" in delivered["text"]
    # ...and it leads with one the RECIPIENT can take. A path outside the reader's fs roots is
    # a pointer it cannot follow: berlin-flat-hunt could not open the clipped tail of a report
    # delivered to it (R4108, 2026-12-12), so the tail was lost despite the row holding it.
    # /api/items is readable with a routine's own token; the file is the fallback, named after.
    text = delivered["text"]
    assert "/api/items" in text, "the note must offer a route a routine token can take"
    assert text.index("/api/items") < text.index(".control/reports.jsonl"), \
        "the reachable route comes FIRST — the file is the fallback for roots that reach it"

    # a detail that fits is untouched and says nothing about truncation
    obs2 = handle_report(loop, {"target": "routine-improver", "title": "short", "detail": "d"})
    assert _rows(home)[1]["detail"] == "d"
    assert "truncated" not in format_observation(obs2).lower()


def test_the_schema_states_the_cap_a_filer_has_to_write_within():
    """R2630: the cap was discoverable only by overrunning it. Two reports lost their tails on
    one day and two more exist solely to re-send them, and `self-audit` carries a local reminder
    whose whole purpose is hand-counting characters before every report — a workaround for a
    number the schema can simply print.
    """
    from rsched.engine.actions.actionschema import ACTION_SCHEMA

    described = ACTION_SCHEMA["properties"]["detail"]["description"]
    assert str(DETAIL_MAX) in described, (
        f"the detail field must state its {DETAIL_MAX}-character delivery cap: {described}")
    assert "whole" in described, "and that the ledger row keeps the full text"
