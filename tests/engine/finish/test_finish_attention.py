"""`finish.attention` (D289): the run marks only the three classes nothing records — a message,
a pivot, a dead end — refused at the action seam otherwise, and a standing finish lands its
marks in `status.json` where the attention read model shows them to the operator."""

from __future__ import annotations

import json

from rsched.engine.actions.finishfields import ATTENTION_FIELD, MAX_MARKS, normalize
from rsched.engine.actions.validate import validate_action
from rsched.readmodels.attention import classify_run
from scripted_endpoint import finish
from scripted_run import _run, probe


def _finish(attention) -> dict:
    return {**finish(summary="**Process:** x\n**Work:** y"), "attention": attention}


def test_a_marked_class_stands_and_a_derived_one_is_refused():
    assert not validate_action(_finish([{"class": "g", "text": "the API has no export"}]))
    refused = validate_action(_finish([{"class": "d", "text": "my goal is met"}]))
    assert any("attention[1].class" in p for p in refused), refused
    assert any("needs its 'text'" in p
               for p in validate_action(_finish([{"class": "c", "text": " "}])))
    assert validate_action(_finish("a dead end"))                         # not a list
    too_many = [{"class": "f", "text": f"pivot {n}"} for n in range(MAX_MARKS + 1)]
    assert any("at most" in p for p in validate_action(_finish(too_many)))


def test_marks_are_numbered_per_class_and_carry_their_detail():
    marks = normalize([{"class": "c", "text": "mailed the venue", "detail": "asked for June"},
                       {"class": "g", "text": "no public API"},
                       {"class": "c", "text": "they replied"}])
    assert [(m["class"], m["id"]) for m in marks] == [("c", "c1"), ("g", "g1"), ("c", "c2")]
    assert marks[0]["detail"] == "asked for June"


def test_a_standing_finish_lands_its_marks_where_the_operator_reads(make_routine, scripted):
    marks = [{"class": "g", "text": "the vendor API has no bulk export",
              "detail": "GET /v2/export answers 404 for every account tier"}]
    _d, _ep, status, run_dir, _events = _run(make_routine, scripted, [
        probe(), {**finish(summary="**Process:** probed\n**Work:** blocked"),
                  "attention": marks}])
    assert status == "ok"
    stored = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    assert stored["attention"] == [{"class": "g", "id": "g1", **marks[0]}]
    rows = classify_run(run_dir)
    assert [(r["class"], r["text"]) for r in rows] == [("g", marks[0]["text"])]


def test_the_field_teaches_every_sub_field_it_can_refuse_a_mark_for():
    """A mark missing `text` is refused ("attention[1] needs its 'text'"), and for two months
    the field's own description named only the OPTIONAL `detail` — so the contract a run reads
    every turn taught the field that is allowed and not the one that is required. Two runs on
    one day (self-audit and bina, 2026-12-10) each lost their finish turn to it. Whatever the
    validator can reject a mark for, the description has to name."""
    description = ATTENTION_FIELD["description"]
    refused = validate_action(_finish([{"class": "c", "detail": "asked for June"}]))
    assert any("needs its 'text'" in p for p in refused), refused
    for field in ("text", "detail"):
        assert f"`{field}`" in description, (
            f"the validator refuses a mark over {field!r}, but `attention`'s description never "
            f"names it: {description!r}")
