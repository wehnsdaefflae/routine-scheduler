"""Untrusted-content provenance: a util's `ingests:` line, and the one hold the first outbound
action meets once outside content has entered a run, its label, and the rebuild a resumed leg owes
it."""

from __future__ import annotations

from types import SimpleNamespace

from reminder_builders import outside_run, outside_util
from rsched.engine.loop import hold
from rsched.engine.reminders import provenance
from rsched.reminders import assist_stats
from rsched.utils import ingests
from rsched.utils.headercheck import header_problems
from scripted_endpoint import finish, util


def test_the_ingests_line_is_read_and_a_word_outside_its_vocabulary_refused():
    assert ingests.declared("x — t.\ningests: web, mail\n") == ("web", "mail")
    assert ingests.declared("x — t.\ningests: none\n") == ()
    assert ingests.declared("x — t.\n") == ()
    assert ingests.problems("x — t.\ningests: web\n") == []
    src = ('"""x — t.\n\nusage: gu x\ncalls: (none)\ntags: t\nsecrets: (none)\nnet: none\n'
           'fs: none\ningests: webb\n"""\n')
    assert any("'webb' is not one" in p for p in header_problems(src))


def test_a_caller_brings_in_what_its_callees_fetch(tmp_path):
    outside_util(tmp_path, "pager", ingests="web")
    outside_util(tmp_path, "digest", calls="pager")
    outside_util(tmp_path, "notifier")
    assert ingests.of_util(tmp_path, "digest") == ("web",)
    assert ingests.of_util(tmp_path, "notifier") == ()
    assert ingests.of_util(tmp_path, "nothing-here") == ()


def test_the_first_send_after_outside_content_is_held_once_and_labelled(
        make_routine, scripted, monkeypatch):
    """One hold per run, naming where the content came from: the same send sent again runs, its
    label reaches the tally, and a later send is not held."""
    again = {**util("notifier", ["send", "hi"]),
             "remind_feedback": {"id": provenance.KEY, "label": "didnt"}}
    d, obs = outside_run(make_routine, scripted, monkeypatch, [
        util("fetcher", ["https://example.org"]), util("notifier", ["send", "hi"]), again,
        util("notifier", ["send", "later"]), finish()])

    assert obs[0]["ingested"] == {"util": "fetcher", "sources": ["web"], "turn": 1}
    assert obs[1]["kind"] == "provenance_hold" and obs[1]["key"] == provenance.KEY
    assert obs[1]["ingested"]["util"] == "fetcher"
    assert [o["kind"] for o in obs[2:4]] == ["util", "util"]
    tally = assist_stats.read(d)[provenance.KEY]
    assert tally["fires"] == 1 and tally["didnt"] == 1


def test_a_send_with_nothing_from_outside_in_the_run_is_not_held(
        make_routine, scripted, monkeypatch):
    _d, obs = outside_run(make_routine, scripted, monkeypatch, [
        util("notifier", ["send", "hi"]), util("fetcher", ["https://example.org"]), finish()])
    assert obs[0]["kind"] == "util" and "ingested" not in obs[0]
    assert obs[1]["ingested"]["util"] == "fetcher"


def test_a_resumed_leg_rebuilds_what_entered_and_that_the_hold_was_spent():
    events = [
        {"type": "observation", "payload": {"kind": "util", "exit": 0,
                                            "ingested": {"util": "fetcher", "turn": 1}}},
        {"type": "observation", "payload": {"kind": "provenance_hold", "key": provenance.KEY}},
    ]
    loop = SimpleNamespace()
    provenance.rebuild(loop, events)
    hold.rebuild(loop, events)
    assert loop.ingested == {"util": "fetcher", "turn": 1}
    assert hold.held_before(loop, provenance.SOURCE, provenance.KEY)


def test_outbound_is_a_sending_verb_a_reserved_channel_or_a_shell(tmp_path):
    outside_util(tmp_path, "browser", ingests="web")
    grants = SimpleNamespace(gated_verbs={"mail": {"send": ("outbound-mail",)}},
                             gated_utils={"ntfy": ("notifications",), "browser": ("b",)})
    loop = SimpleNamespace(ctx=SimpleNamespace(grants=grants,
                                               server=SimpleNamespace(libraries_home=tmp_path)))
    out = [provenance.is_outbound(loop, a) for a in (
        {"kind": "util", "name": "git", "args": ["push"]},
        {"kind": "util", "name": "mail", "args": ["send", "x"]},
        {"kind": "util", "name": "ntfy", "args": ["hello"]},
        {"kind": "shell", "command": "curl x"},
        {"kind": "util", "name": "mail", "args": ["read"]},
        {"kind": "util", "name": "browser", "args": ["open", "x"]},
        {"kind": "write_file", "path": "a"})]
    assert out == [True, True, True, True, False, False, False]
