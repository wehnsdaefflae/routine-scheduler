"""When a conversation is offered a playbook: after real work, or at its own ending however short, and
never while it is working. One reason wins, so the console asks in one place."""

from __future__ import annotations

from types import SimpleNamespace

from rsched.readmodels.playbook_offer import SUBSTANTIAL_TURNS, offer


def _info(*runs):
    """A RoutineInfo-shaped stand-in: `runs` newest-first, as the registry yields them."""
    return SimpleNamespace(runs=list(runs))


def _run(turn: int, summary: str = "did the thing", *, final: bool | None = None,
         state: str = "finished") -> SimpleNamespace:
    """A RunInfo-shaped stand-in: `final` is the reply's own claim, `state` whether anything is
    still happening."""
    return SimpleNamespace(turn=turn, summary=summary, final=final, state=state)


def test_a_conversation_that_did_real_work_is_offered_a_playbook():
    """The reason is a fragment completing the console's lead-in, which already says the
    conversation did real work; the composed sentence is read in
    tests/ui/conversations/test_playbook_offer.py."""
    o = offer(_info(_run(SUBSTANTIAL_TURNS)), bound_playbook=None)
    assert o["show"] is True
    assert (o["mode"], o["why"]) == ("save", "turns")
    assert str(SUBSTANTIAL_TURNS) in o["reason"]
    assert "playbook" in o["reason"]
    assert "turns of work" not in o["reason"]


def test_a_short_exchange_is_not_nagged():
    """A one-reply question is the commonest conversation, and the verdict says what the bar is."""
    o = offer(_info(_run(2)), bound_playbook=None)
    assert o["show"] is False
    assert "2 turns" in o["reason"]
    assert str(SUBSTANTIAL_TURNS) in o["reason"], "the reason must say what the bar is"


def test_a_live_conversation_waits_for_its_reply():
    """A run with no summary has not finished its reply; an offer now would distil half a procedure.
    """
    o = offer(_info(_run(40, summary="")), bound_playbook=None)
    assert o["show"] is False
    assert "still working" in o["reason"]


def test_a_conversation_that_never_ran_is_not_offered_anything():
    """Every verdict carries a reason a person can read."""
    o = offer(_info(), bound_playbook=None)
    assert o["show"] is False
    assert o["turns"] == 0
    assert o["reason"], "every verdict carries a reason the operator can read"


def test_a_seeded_conversation_is_offered_the_refinement_not_a_duplicate():
    """It came from a playbook, so saving it again would grow the collection by a near copy."""
    o = offer(_info(_run(30)), bound_playbook="research-and-report")
    assert o["show"] is True
    assert o["mode"] == "update"
    assert "research-and-report" in o["reason"]


def test_the_newest_finished_run_is_the_one_measured():
    """A fresh live reply on top of finished work does not hide the offer."""
    o = offer(_info(_run(3, summary=""), _run(25)), bound_playbook=None)
    assert o["show"] is True
    assert o["turns"] == 25


def test_a_finished_conversation_is_offered_a_playbook_however_short_it_was():
    """A reply that declares itself final ended the conversation: the procedure is whole."""
    o = offer(_info(_run(3, final=True)), bound_playbook=None)
    assert o["show"] is True
    assert o["why"] == "final", "the console renders a final offer in a different place"
    assert o["mode"] == "save"
    assert "playbook" in o["reason"]


def test_a_live_conversation_is_not_called_done_however_it_declared_itself():
    """A final reply resumed by a further message is working again; only the turn count still speaks
    for an offer."""
    o = offer(_info(_run(30, final=True, state="running")), bound_playbook=None)
    assert o["why"] == "turns", "a live reply's `final: true` must not read as an ending"
    assert o["show"] is True


def test_a_reply_that_handed_back_with_work_open_is_not_an_ending():
    """`final: false` is a real claim, that goals are still open."""
    o = offer(_info(_run(3, final=False)), bound_playbook=None)
    assert o["show"] is False
    assert o["why"] == ""


def test_a_finished_conversation_seeded_from_a_playbook_is_offered_the_refinement():
    """Both rules together: asked at the ending, for the playbook it came from."""
    o = offer(_info(_run(4, final=True)), bound_playbook="research-and-report")
    assert o["show"] is True and o["why"] == "final"
    assert o["mode"] == "update"
    assert "research-and-report" in o["reason"]


def test_the_two_reasons_never_fire_at_once():
    """A conversation with both reasons is asked at its ending and nowhere else."""
    o = offer(_info(_run(SUBSTANTIAL_TURNS + 10, final=True)), bound_playbook=None)
    assert o["show"] is True
    assert o["why"] == "final"


def test_the_threshold_is_reported_so_a_reader_can_check_the_verdict():
    """Both sides of the bar, with the bar and the count beside each verdict."""
    for turns in (0, 1, SUBSTANTIAL_TURNS - 1, SUBSTANTIAL_TURNS, SUBSTANTIAL_TURNS + 100):
        o = offer(_info(_run(turns)), bound_playbook=None)
        assert o["threshold"] == SUBSTANTIAL_TURNS
        assert o["turns"] == turns
        assert o["show"] is (turns >= SUBSTANTIAL_TURNS)
