"""A routine is created only when the user approved that draft: the call carries the draft's token,
an answer of theirs carries it too, and a changed design turns the token over. Each test is one
shape of a call that lacks one of those (R4101)."""

from __future__ import annotations

import json

from create_routine_builders import ACTION, approve_draft, creation_ctx, creation_server
from rsched.engine.actions.create_routine import confirm as confirm_gate
from rsched.engine.actions.create_routine import handler
from rsched.engine.actions.create_routine.draft import DRAFT_RELPATH


def _later_leg(ctx) -> dict:
    """A later conversation leg, its own process, without any approval."""
    import os

    path = ctx.routine.dir / DRAFT_RELPATH
    draft = json.loads(path.read_text(encoding="utf-8"))
    draft["pid"] = os.getpid() + 1
    path.write_text(json.dumps(draft), encoding="utf-8")
    return draft


def _say(ctx, text: str, *, source: str = "web") -> None:
    """One user utterance on the run's transcript, as the engine records it."""
    with (ctx.root_run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user_injection",
                             "payload": {"text": text, "source": source}}) + "\n")


def test_the_preview_hands_out_the_token_and_says_what_must_carry_it(tmp_path):
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    token = obs["confirm_token"]
    assert token.startswith("confirm-")
    # the contract travels with the preview: the token, and whose words must carry it
    assert token in obs["next"] and "USER's own answer" in obs["next"]


def test_a_later_leg_alone_creates_nothing(tmp_path):
    """The old gate: identical fields plus a different process WAS the confirmation."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    handler.handle_create_routine(ctx, dict(ACTION))
    _later_leg(ctx)
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    assert obs.get("held") and not obs.get("created")
    assert not (server.routines_home / ACTION["target"]).exists()


def test_impatient_free_text_is_not_an_approval(tmp_path):
    """A user who only complains has approved nothing, though the call carries the right token."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    handler.handle_create_routine(ctx, dict(ACTION))
    draft = _later_leg(ctx)
    _say(ctx, "i don't see the account being created yet")
    obs = handler.handle_create_routine(
        ctx, {**ACTION, "confirm": confirm_gate.token_for(draft)})
    assert obs.get("held") and not obs.get("created")
    assert not (server.routines_home / ACTION["target"]).exists()


def test_an_answer_to_a_sibling_question_of_the_same_batch_is_not_an_approval(tmp_path):
    """What made the misread easy: one card asked "create the routine?" while another asked
    "which account?", and the answer came back on the second."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    token = obs["confirm_token"]
    draft = _later_leg(ctx)
    with (ctx.root_run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        for ev in ({"type": "question",
                    "payload": {"qid": "q-go", "batch": "b1", "question": "Create it?",
                                "options": [f"Yes, create it — {token}", "Hold on"]}},
                   {"type": "question",
                    "payload": {"qid": "q-mail", "batch": "b1",
                                "question": "Which account for portal signups?",
                                "options": ["the gmail one", "a new one"]}},
                   # a clear YES — but on the MAIL card, not the go-ahead
                   {"type": "answer",
                    "payload": {"qid": "q-mail", "text": "yes, the gmail one"}}):
            fh.write(json.dumps(ev) + "\n")
    held = handler.handle_create_routine(
        ctx, {**ACTION, "confirm": confirm_gate.token_for(draft)})
    assert held.get("held") and not held.get("created")
    assert not (server.routines_home / ACTION["target"]).exists()


def test_the_model_cannot_approve_in_the_users_place(tmp_path):
    """The token is not a secret — the preview prints it. What the model cannot do is BE the
    user: its own narration carrying the token is no approval, or the gate gates nothing."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    token = obs["confirm_token"]
    draft = _later_leg(ctx)
    with (ctx.root_run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "assistant_action",
                             "payload": {"say": f"Confirming with {token}",
                                         "kind": "create_routine"}}) + "\n")
    # …and the engine's own injected prose is not the user speaking either
    _say(ctx, f"budget nudge mentioning {token}", source="engine")
    held = handler.handle_create_routine(
        ctx, {**ACTION, "confirm": confirm_gate.token_for(draft)})
    assert held.get("held") and not held.get("created")
    assert not (server.routines_home / ACTION["target"]).exists()


def test_a_wrong_token_creates_nothing_and_the_refusal_teaches_the_right_one(tmp_path):
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    draft = _later_leg(ctx)
    approve_draft(ctx, obs)                                   # the user DID approve this draft
    held = handler.handle_create_routine(ctx, {**ACTION, "confirm": "confirm-deadbeef"})
    assert held.get("held") and not held.get("created")
    assert confirm_gate.token_for(draft) in held["held"]      # the refusal says which
    assert not (server.routines_home / ACTION["target"]).exists()


def test_the_users_own_pick_of_the_go_ahead_option_materializes(tmp_path):
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    _later_leg(ctx)
    created = handler.handle_create_routine(ctx, approve_draft(ctx, obs))
    assert created.get("created") and not created.get("held")
    assert (server.routines_home / ACTION["target"]).is_dir()


def test_a_plain_yes_on_the_go_ahead_card_is_an_approval(tmp_path):
    """The console posts the picked option verbatim, but a person may also just type "yes" on
    that card — the record says WHICH question they answered, so that is consent too."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    token = obs["confirm_token"]
    _later_leg(ctx)
    with (ctx.root_run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        for ev in ({"type": "question",
                    "payload": {"qid": "q-go", "question": "Create it?",
                                "options": [f"Yes, create it — {token}", "Hold on"]}},
                   {"type": "answer", "payload": {"qid": "q-go", "text": "yes"}}):
            fh.write(json.dumps(ev) + "\n")
    created = handler.handle_create_routine(ctx, {**ACTION, "confirm": token})
    assert created.get("created")


def test_a_decline_on_the_go_ahead_card_creates_nothing(tmp_path):
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    token = obs["confirm_token"]
    _later_leg(ctx)
    with (ctx.root_run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        for ev in ({"type": "question",
                    "payload": {"qid": "q-go", "question": "Create it?",
                                "options": [f"Yes, create it — {token}", "Hold on"]}},
                   {"type": "answer", "payload": {"qid": "q-go", "text": "Hold on"}}):
            fh.write(json.dumps(ev) + "\n")
    held = handler.handle_create_routine(ctx, {**ACTION, "confirm": token})
    assert held.get("held") and not held.get("created")
    assert not (server.routines_home / ACTION["target"]).exists()


def test_an_ask_back_settles_nothing(tmp_path):
    """An `intermediate` answer ends the wait and decides nothing — it must not confirm."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    token = obs["confirm_token"]
    _later_leg(ctx)
    with (ctx.root_run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        for ev in ({"type": "question",
                    "payload": {"qid": "q-go", "question": "Create it?",
                                "options": [f"Yes, create it — {token}", "Hold on"]}},
                   {"type": "answer",
                    "payload": {"qid": "q-go", "text": "yes — but what does it cost?",
                                "intermediate": True}}):
            fh.write(json.dumps(ev) + "\n")
    held = handler.handle_create_routine(ctx, {**ACTION, "confirm": token})
    assert held.get("held") and not held.get("created")


def test_a_design_change_rotates_the_token_in_the_same_second(tmp_path):
    """An approval buys exactly the design it was given. `created_at` has second resolution,
    so the token is seeded on the draft's whole identity — otherwise a rename inside one second
    would inherit the approval of the draft it replaced."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    first = handler.handle_create_routine(ctx, dict(ACTION))
    draft = json.loads((ctx.routine.dir / DRAFT_RELPATH).read_text(encoding="utf-8"))
    renamed = {**draft, "name": "Arxiv digest"}
    assert confirm_gate.token_for(renamed) != first["confirm_token"]
    assert confirm_gate.token_for(draft) == first["confirm_token"]      # and it is stable


def test_an_approval_of_the_old_design_cannot_confirm_the_new_one(tmp_path):
    """The whole point of rotating: they approved a routine called "Arxiv reading list", and a
    renamed draft must not inherit that yes."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    first = handler.handle_create_routine(ctx, dict(ACTION))
    _later_leg(ctx)
    approve_draft(ctx, first)                                    # approved: the ORIGINAL design
    changed = dict(ACTION, name="Arxiv digest")
    redrafted = handler.handle_create_routine(
        ctx, {**changed, "confirm": first["confirm_token"]})
    assert redrafted.get("updated") and not redrafted.get("created")
    _later_leg(ctx)
    held = handler.handle_create_routine(
        ctx, {**changed, "confirm": first["confirm_token"]})
    assert held.get("held") and not held.get("created")
    assert not (server.routines_home / ACTION["target"]).exists()


def test_an_unreadable_transcript_is_not_an_approval(tmp_path):
    """Fails CLOSED: no evidence is not consent."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    obs = handler.handle_create_routine(ctx, dict(ACTION))
    _later_leg(ctx)
    (ctx.root_run_dir / "transcript.jsonl").unlink(missing_ok=True)
    held = handler.handle_create_routine(
        ctx, {**ACTION, "confirm": obs["confirm_token"]})
    assert held.get("held") and not held.get("created")
