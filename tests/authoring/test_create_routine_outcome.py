"""Creation collects the OUTCOME contract (authoring/outcome_contract.py): `create_routine` creates or
queues nothing without `produces`, writes it into the new routine.yaml as declared, and the
recipe it builds names the measures in `## Done when` — so a routine is born answering "what is
this for, counted how", the question freelance-radar was never asked."""

import json
import os

import yaml

from create_routine_builders import ACTION, _approve, _ctx, _server
from helpers import PRODUCES
from rsched.authoring import decompose, decompose_prompts, outcome_contract
from rsched.config.outcome import OutcomeConfig
from rsched.endpoints.base import Completion
from rsched.engine.actions.create_routine import confirm as confirm_gate
from rsched.engine.actions.create_routine import handler
from rsched.engine.actions.create_routine.draft import DRAFT_RELPATH
from rsched.library import donewhen
from rsched.setup.routine import names_a_measure


def _confirmed(ctx, action: dict) -> dict:
    """Draft, then confirm from a later leg in which the USER approved it (R4101).

    A reply runs as its own process (the pid), and since R4101 the confirming call must also
    present the draft's token with the user's own approval of it on the transcript.
    """
    handler.handle_create_routine(ctx, action)
    path = ctx.routine.dir / DRAFT_RELPATH
    if path.is_file():
        draft = json.loads(path.read_text(encoding="utf-8"))
        draft["pid"] = os.getpid() + 1
        path.write_text(json.dumps(draft), encoding="utf-8")
        action = _approve(ctx, {"confirm_token": confirm_gate.token_for(draft)}, action)
    return handler.handle_create_routine(ctx, action)


def test_the_words_become_the_contract():
    got = outcome_contract.parse(["principal: Mark",
                                  "interviews · count · higher — interviews booked",
                                  "weight_kg | level | lower -- his weight this morning"])
    assert isinstance(got, OutcomeConfig) and got.principal == "Mark"
    assert [(m.id, m.kind, m.better) for m in got.measures] == [
        ("interviews", "count", "higher"), ("weight_kg", "level", "lower")]
    assert got.measures[0].label == "interviews booked"


def test_a_contract_that_is_not_one_is_named_never_guessed():
    assert "no outcome" in outcome_contract.parse([])
    assert "neither form" in outcome_contract.parse(["principal: M", "lots of interviews"])
    assert "principal" in outcome_contract.parse(["x · count · higher — x"])
    assert "repeat" in outcome_contract.parse(["principal: M", "x · count · higher — a",
                                               "x · level · lower — b"])
    assert "two `principal:`" in outcome_contract.parse(["principal: M", "principal: N"])


def test_the_draft_asks_for_it_and_the_confirm_refuses_without_it(tmp_path):
    server = _server(tmp_path)
    ctx = _ctx(server, home="conversations_home")
    bare = {k: v for k, v in ACTION.items() if k != "produces"}
    draft = handler.handle_create_routine(ctx, bare)
    assert draft["draft"] and "`produces`" in draft["next"]
    obs = _confirmed(ctx, bare)
    assert obs["rejected"] and "outcome contract is not settled" in obs["reason"]
    assert not (server.routines_home / ACTION["target"]).exists()


def test_a_malformed_contract_is_refused_at_the_draft(tmp_path):
    server = _server(tmp_path)
    ctx = _ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, {**ACTION, "produces": ["lots of papers"]})
    assert obs["rejected"] and "neither form" in obs["reason"]
    assert not (ctx.routine.dir / DRAFT_RELPATH).exists()


def test_a_scheduled_run_queues_nothing_without_it(tmp_path):
    from rsched.messages import pending

    server = _server(tmp_path)
    bare = {k: v for k, v in ACTION.items() if k != "produces"}
    obs = handler.handle_create_routine(_ctx(server, home="routines_home"), bare)
    assert obs["rejected"] and not obs.get("queued")
    assert pending.load_all(server.routines_home) == []


def test_the_created_routine_declares_it_and_its_recipe_names_it(tmp_path):
    from rsched.config import load_routine
    from rsched.setup.routine import outcome_nodes

    server = _server(tmp_path)
    obs = _confirmed(_ctx(server, home="conversations_home"), dict(ACTION))
    assert obs.get("created")
    made = server.routines_home / ACTION["target"]
    raw = yaml.safe_load((made / "routine.yaml").read_text(encoding="utf-8"))
    assert raw["outcome"] == outcome_contract.parse(PRODUCES).model_dump()
    assert any(names_a_measure(line["text"], ["replies"]) for line in donewhen.read(made))
    # Born declared, NAMED and MEASURING: the contract was demanded, so the measuring script is
    # scaffolded from the same lines (D286) and the routine owes its own page nothing. Until
    # 0.535.x this row read `unmeasured` at birth — "it declares an outcome but has no
    # scripts/outcome.py to measure it" — and every run recorded an outcome error instead of a
    # reading (`drawerrr-irreversible-actions`, created 2026-11-10, flagged itself at once).
    cfg, _ = load_routine(made)
    assert (made / "scripts" / "outcome.py").is_file()
    assert [r.get("state") for r in outcome_nodes(server, cfg)] == []


def test_the_generator_is_told_the_measures_and_the_line_to_write():
    cfg = outcome_contract.parse(PRODUCES)
    assert isinstance(cfg, OutcomeConfig)
    prompt = decompose_prompts.outcome_note(cfg)
    assert "`replies` (count, higher is better)" in prompt
    assert outcome_contract.done_when_line(cfg) in prompt and "scripts/outcome.py" in prompt
    assert decompose_prompts.outcome_note(None) == ""


def test_a_hand_made_proposal_without_it_is_not_materialized(tmp_path):
    from rsched.messages import pending
    from servers import authed_client, seeded_server

    server = seeded_server(tmp_path)
    rec = pending.queue(server, kind="create_routine", routine="scout",
                        run_id="scout:20261017-000000", summary="routine 'nox'",
                        fields={"slug": "nox", "name": "Nox", "instruction": "p",
                                "workflow": "general-task"})
    with authed_client(server) as client:
        r = client.post(f"/api/pending-creations/{rec['id']}/materialize")
    assert r.status_code == 422 and "outcome contract" in r.text
    assert not (server.routines_home / "nox").exists()


def test_a_recipe_whose_done_when_names_no_measure_is_regenerated(monkeypatch):
    """The generator is held to the line like the format it is told: a main whose Done-when
    names no measure is refused and asked again — and the second answer is the one kept."""
    from types import SimpleNamespace

    from rsched.library import donewhen as dw

    cfg = outcome_contract.parse(PRODUCES)
    outline = {"stages": [{"name": "work", "scope": "do it", "inputs": "-", "outputs": "-"}]}
    plain = "## Run flow\n\n1. **work** — `stages/work.md`\n\n## Done when\n\n- d1 — it ran\n"
    named = plain + f"- d2 — {outcome_contract.done_when_line(cfg)}\n"
    answers = iter([outline, {"main": plain}, {"main": named},
                    {"body": "Read the inbox.\nWrite the record."}])
    # A REAL Completion out of the scripted endpoint (F766): a namespace standing in for one is
    # missing whatever field production reads next — see tests/policy/test_double_conformance.py.
    endpoint = SimpleNamespace(complete=lambda *_a, **_k: Completion(
        parsed=next(answers), text=""))
    ref = SimpleNamespace(model="m", effort="", temperature=None, max_tokens=0)
    monkeypatch.setattr(decompose, "DECOMPOSE_ATTEMPTS", 2)
    main, _ = decompose.generate_recipe(lambda: (endpoint, ref), "raw", "task", pins=[],
                                        done_when=[], never=[], slug="general-task",
                                        outcome=cfg)
    assert any(names_a_measure(line["text"], ["replies"]) for line in dw.parse(main))
