"""A `config_patch` may be offered beside at most ONE option, refused at ask time (b10). The apply path carries out the PATCH whichever option is picked while the stored answer records the OPTION, and nothing compares them — so a card could tell the user one thing and do another, invisibly. Measured on a three-option card recommending a metered model: the operator picked a different option in the words "and not metered", his answer came back reading `config_patch APPLIED`, and what went live was the recommendation he had rejected. Under test is the refusal, that it happens BEFORE any record exists, that its wording teaches the two shapes that are allowed, and that neither an ordinary apply card (a patch with no options) nor a patch-free multi-option ask is touched."""

from __future__ import annotations

import json

from rsched.config import ServerConfig, load_routine
from rsched.engine.asks import askbatch
from rsched.engine.asks.interact import handle_ask
from rsched.engine.budgets.budgets_config import Budgets
from rsched.engine.loop.run_context import RunContext
from rsched.runs.transcript import Transcript
from rsched.settings import config_bridge

TS = "20261202-150000"
PATCH = {"budgets": {"max_turns": 90}}


def _ctx(routine_dir) -> RunContext:
    cfg, _problems = load_routine(routine_dir)
    assert cfg is not None
    run_dir = routine_dir / "runs" / TS
    run_dir.mkdir(parents=True)
    ctx = RunContext(routine=cfg, server=ServerConfig(), registry=None, run_ts=TS,
                     run_dir=run_dir, transcript=Transcript(run_dir / "transcript.jsonl"),
                     budgets=Budgets.from_config(cfg.budgets))
    ctx.turn = 3
    return ctx


def _loop(ctx):
    class _Loop:
        pass
    loop = _Loop()
    loop.ctx = ctx
    loop.dialog_qids = {}
    return loop


def _records(routine_dir) -> list[dict]:
    pending = sorted((routine_dir / "questions" / "pending").glob("*.json"))
    return [json.loads(p.read_text(encoding="utf-8")) for p in pending]


def _ask(**fields) -> dict:
    return {"kind": "ask_user", "say": "asking", **fields}


def test_the_predicate_is_the_combination_and_nothing_else():
    """One patch beside several options is the dishonest shape. A patch with no options is the
    ordinary apply card; options with no patch are an ordinary choice; one option beside a patch
    is the shape the operator asked for."""
    assert config_bridge.patch_options(PATCH, ["a", "b"])
    assert config_bridge.patch_options(PATCH, ["a", "b", "c"])
    assert not config_bridge.patch_options(PATCH, [])
    assert not config_bridge.patch_options(PATCH, None)
    assert not config_bridge.patch_options(PATCH, ["raise it to 90"])
    assert not config_bridge.patch_options(None, ["a", "b"])
    assert not config_bridge.patch_options({}, ["a", "b"])


def test_the_refusal_teaches_both_shapes_that_are_allowed():
    """A refusal that does not say what to do instead costs the run another turn to find out,
    and this one has two correct answers depending on what the run actually wanted."""
    error = config_bridge.patch_options(PATCH, ["raise it", "leave it", "something else"])
    assert "at most ONE option" in error
    assert "offers 3" in error
    assert "restates this patch's own payload" in error
    assert "drop the `config_patch`" in error


def test_a_patch_beside_several_options_files_no_record_at_all(make_routine):
    """Refused at the seam that WRITES the record, so it reaches no surface of his — the point
    of refusing at ask time rather than at apply time."""
    d = make_routine(slug="twoopt")
    obs = handle_ask(_loop(_ctx(d)),
                     _ask(question="Which model?", options=["keep GLM", "switch to Kimi"],
                          config_patch={"models": {"uncensored": "Kimi"}}),
                     poll_s=0.01)
    assert obs["kind"] == "ask_user"
    assert "at most ONE option" in obs["error"]
    assert _records(d) == [], "a refused ask must file nothing"


def test_one_option_beside_a_patch_is_filed_with_its_patch(make_routine):
    """The shape the operator asked for: one option whose text restates the payload."""
    d = make_routine(slug="oneopt")
    handle_ask(_loop(_ctx(d)),
               _ask(question="Raise the turn budget to 90?", options=["raise it to 90"],
                    config_patch=PATCH), poll_s=0.01)
    [record] = _records(d)
    assert record["options"] == ["raise it to 90"]
    assert record["config_patch"] == PATCH


def test_an_apply_card_with_no_options_is_untouched(make_routine):
    """The common case — the whole card IS the proposal — and it must keep working."""
    d = make_routine(slug="noopt")
    handle_ask(_loop(_ctx(d)), _ask(question="Raise the turn budget to 90?",
                                    config_patch=PATCH), poll_s=0.01)
    [record] = _records(d)
    assert record["config_patch"] == PATCH
    assert record["options"] == []


def test_a_multi_option_question_without_a_patch_is_untouched(make_routine):
    """Nothing about offering choices is wrong; it is offering ONE executable payload beside
    several of them that is."""
    d = make_routine(slug="plainopt")
    handle_ask(_loop(_ctx(d)), _ask(question="Which day?", options=["Mon", "Tue", "Wed"]),
               poll_s=0.01)
    [record] = _records(d)
    assert record["options"] == ["Mon", "Tue", "Wed"]
    assert "config_patch" not in record


def test_a_batch_entry_is_refused_on_its_own_and_the_others_still_file(make_routine):
    """A batch files each question through the same seam, so the guard covers it — and a
    refusal must not cost the sibling questions their cards."""
    d = make_routine(slug="batchopt")
    obs = askbatch.handle(_loop(_ctx(d)), _ask(questions=[
        {"question": "Which model?", "options": ["keep", "switch"], "config_patch": PATCH},
        {"question": "Which day?", "options": ["Mon", "Tue"]}]), poll_s=0.01)

    assert obs["count"] == 1, "only the honest question reached his page"
    assert len(obs["refused"]) == 1
    assert "at most ONE option" in obs["refused"][0]["error"]
    questions = [r["question"] for r in _records(d)]
    assert questions == ["Which day?"]
