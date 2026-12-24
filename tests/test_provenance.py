"""Untrusted-content provenance (D259 item 3): a util's `ingests:` line, and the ONE hold the first
outbound action meets once outside content has entered a run — its wording, its label tally, and
the rebuild a resumed leg owes it."""

from __future__ import annotations

from types import SimpleNamespace

from helpers import server_for
from rsched.engine.loop import hold
from rsched.engine.loop.runtime import run_routine
from rsched.engine.reminders import provenance
from rsched.execution import utils_run
from rsched.reminders import assist_stats
from rsched.runs.transcript import read_events
from rsched.utils import catalog, ingests, library
from rsched.utils.headercheck import header_problems
from scripted_endpoint import finish, util


def _util(home, name: str, *, ingests_line: str = "", calls: str = "(none)") -> None:
    d = home / "utils" / name
    d.mkdir(parents=True, exist_ok=True)
    extra = f"{ingests_line}\n" if ingests_line else ""
    (d / "main.py").write_text(
        f'"""{name} — t.\n\nusage: gu {name} [send TEXT]\ncalls: {calls}\ntags: t\n'
        f'secrets: (none)\nnet: outbound\nfs: none\n{extra}"""\n', encoding="utf-8")


def test_the_ingests_line_is_read_and_a_word_outside_its_vocabulary_refused():
    assert ingests.declared("x — t.\ningests: web, mail\n") == ("web", "mail")
    assert ingests.declared("x — t.\ningests: none\n") == ()
    assert ingests.declared("x — t.\n") == ()
    assert ingests.problems("x — t.\ningests: web\n") == []
    src = ('"""x — t.\n\nusage: gu x\ncalls: (none)\ntags: t\nsecrets: (none)\nnet: none\n'
           'fs: none\ningests: webb\n"""\n')
    assert any("'webb' is not one" in p for p in header_problems(src))


def test_a_caller_brings_in_what_its_callees_fetch(tmp_path):
    _util(tmp_path, "pager", ingests_line="ingests: web")
    _util(tmp_path, "digest", calls="pager")
    _util(tmp_path, "notifier")
    assert ingests.of_util(tmp_path, "digest") == ("web",)
    assert ingests.of_util(tmp_path, "notifier") == ()
    assert ingests.of_util(tmp_path, "nothing-here") == ()


def _run(make_routine, scripted, monkeypatch, replies, slug):
    monkeypatch.setattr(library, "exists", lambda home, name: True)
    monkeypatch.setattr(catalog, "list_utils", lambda home: [])
    monkeypatch.setattr(utils_run, "run_util", lambda home, name, args, **_kw: (0, "ok", ""))
    d = make_routine(slug=slug)
    server = server_for(d)
    _util(server.libraries_home, "fetcher", ingests_line="ingests: web")
    _util(server.libraries_home, "notifier")
    scripted(replies)
    status, run_dir = run_routine(d, server, run_ts="20261209-090000")
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    return d, [e["payload"] for e in events if e["type"] == "observation"]


def test_the_first_send_after_outside_content_is_held_once_and_labelled(
        make_routine, scripted, monkeypatch):
    """Fetch, send (held), the same send again (runs, labelled), another send (runs): one hold
    per run, its observation naming where the content came from, its label in the tally."""
    again = {**util("notifier", ["send", "hi"]),
             "remind_feedback": {"id": provenance.KEY, "label": "didnt"}}
    d, obs = _run(make_routine, scripted, monkeypatch, [
        util("fetcher", ["https://example.org"]), util("notifier", ["send", "hi"]), again,
        util("notifier", ["send", "later"]), finish()], "prov1")

    assert obs[0]["ingested"] == {"util": "fetcher", "sources": ["web"], "turn": 1}
    assert obs[1]["kind"] == "provenance_hold" and obs[1]["key"] == provenance.KEY
    assert obs[1]["ingested"]["util"] == "fetcher"
    assert [o["kind"] for o in obs[2:4]] == ["util", "util"]
    tally = assist_stats.read(d)[provenance.KEY]
    assert tally["fires"] == 1 and tally["didnt"] == 1


def test_a_send_with_nothing_from_outside_in_the_run_is_not_held(
        make_routine, scripted, monkeypatch):
    _d, obs = _run(make_routine, scripted, monkeypatch, [
        util("notifier", ["send", "hi"]), util("fetcher", ["https://example.org"]), finish()],
        "prov2")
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
    _util(tmp_path, "browser", ingests_line="ingests: web")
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


def test_the_hold_table_names_each_layers_own_source():
    """`is_hold` and the ledger's rebuild read one table, so a kind cannot be recognised by
    one and keyed differently by the other — and the key is the layer's own."""
    from rsched.engine.assists import assist
    from rsched.engine.reminders import remind

    assert hold.HOLD_SOURCES == {"reminder_hold": remind.SOURCE, "assist_hold": assist.SOURCE,
                                 provenance.KIND: provenance.SOURCE}
