"""Every gate a call passes, it passes on the turn that STARTS it, flagged or not. A thread cannot
ask anyone anything, so `background: true` defers the work and never the decision: a call that is
held, refused or waiting for an answer has started nothing."""

import pytest
import yaml

from background_builders import background, observations, started, stub_util
from helpers import reminder, seed_local_reminders, set_capabilities
from rsched.engine.actions import route
from rsched.engine.asks import rootcheck
from rsched.engine.asks.exposure import withheld_for_util
from scripted_endpoint import finish, util
from scripted_run import run_scripted

SECRET = "BG_TOKEN"

SCRIPT = f'''# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""mailer — a script that declares a credential.

net: none
fs: roots
secrets: {SECRET}
"""
'''
CALLS = {"util": util("mailer", say="Backgrounding a call that uses a credential."),
         "script": {"say": "Backgrounding my own helper.", "kind": "script", "name": "mailer"}}


@pytest.fixture
def ran(monkeypatch):
    """Every call that really ran, by kind, with the secrets withheld from it."""
    seen: list[tuple[str, set]] = []

    def run_util(action, ctx):
        seen.append(("util", withheld_for_util(ctx, str(action.get("name"))).names))

    def run_script(*_args, **_kwargs):
        seen.append(("script", set()))
        return 0, "ran", ""

    stub_util(monkeypatch, run_util)
    monkeypatch.setattr("rsched.execution.scripts.run_script", run_script)
    monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda: {SECRET: "v-1"})
    monkeypatch.setattr("rsched.utils.library.exists", lambda _home, _name: True)
    monkeypatch.setattr("rsched.utils.calltree.util_needs", lambda _home, _name: type(
        "N", (), {"secrets": {SECRET}, "optional": set()})())
    return seen


@pytest.fixture
def make_mailer(make_routine):
    """`make_routine`, with a script `mailer` and the given `grants` in its config."""
    def make(*, grants=None, **kwargs):
        d = make_routine(**kwargs)
        (d / "scripts").mkdir()
        (d / "scripts" / "mailer.py").write_text(SCRIPT, encoding="utf-8")
        with (d / "routine.yaml").open("a", encoding="utf-8") as config:
            config.write(yaml.safe_dump({"grants": grants or {}}))
        return d
    return make


@pytest.mark.parametrize("kind", CALLS)
def test_an_undecided_secret_is_asked_about_before_anything_starts(
        kind, make_mailer, scripted, ran):
    """Nobody has decided about the credential, so the starting turn asks; unanswered, nothing is
    started, and that turn's own observation carries the open request."""
    _d, _ep, status, _run_dir, events = run_scripted(
        make_mailer, scripted, [background(CALLS[kind]), finish()],
        budgets={"ask_timeout_min": 0})
    assert status == "ok"
    assert ran == [], "the flag walked around the secret gate"
    assert started(events) == []
    held = observations(events)[0]
    assert held["turn"] == 1 and held["payload"]["pending_secrets"] == [SECRET]


def test_a_declined_secret_is_withheld_from_a_backgrounded_util_not_refused(
        make_mailer, scripted, ran):
    """A recorded decline is an answer: the call starts without the credential, nobody is asked
    again, and `declined_secrets`, which means a call did NOT run, is not on it."""
    _d, _ep, status, _run_dir, events = run_scripted(
        make_mailer, scripted, [background(CALLS["util"]), finish()],
        grants={f"secret:{SECRET}": False})
    assert status == "ok"
    assert ran == [("util", {SECRET})]
    assert len(started(events)) == 1
    assert not [e for e in observations(events) if e["payload"].get("declined_secrets")]
    assert not [e for e in events if e["type"] == "question"]


def test_a_reminder_holds_a_flagged_call_before_it_starts(make_routine, scripted, monkeypatch):
    """The hold comes back on the starting turn with nothing in flight; the same call sent again
    is the one that starts."""
    ran = []
    stub_util(monkeypatch, lambda action, _ctx: ran.append(action["name"]))

    def make(**kwargs):
        d = make_routine(**kwargs)
        set_capabilities(d, reminders="local")
        seed_local_reminders(d, [reminder()])
        return d

    call = background(util("danger", args=["x"], say="Backgrounding it."))
    *_, events = run_scripted(make, scripted, [call, call, finish()])
    first, second = observations(events)[:2]
    assert first["turn"] == 1 and first["payload"]["kind"] == "reminder_hold"
    assert not first["payload"].get("started")
    assert second["turn"] == 2 and second["payload"]["started"] is True
    assert ran == ["danger"]


def test_the_root_check_answers_a_flagged_call_before_it_starts(monkeypatch):
    """The root command check may refuse any kind; a refusal is the starting turn's answer and
    the call never reaches the thread."""
    refusal = {"kind": "shell", rootcheck.REFUSED: True}
    monkeypatch.setattr(rootcheck, "gate", lambda _loop, _action: refusal)
    loop = object()         # has no `background` to start a call on
    assert route.dispatch_checked(loop, background({"kind": "shell", "command": "x"}),
                                  None) is refusal
