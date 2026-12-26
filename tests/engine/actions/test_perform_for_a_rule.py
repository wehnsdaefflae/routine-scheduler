"""A held rule has the engine perform an action, through a real run: what the model reads, what
the record keeps, and everything that stops it — quietly, and never by asking a person."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import yaml

from assist_builders import hold_rule
from helpers import prompt_text, server_for, set_capabilities, transcript_events
from rsched.core.paths import atomic_write_json
from rsched.engine.actions import perform as perform_mod
from rsched.engine.actions import route
from rsched.engine.assists import assist
from rsched.engine.assists.state import MAX_PER_BOUNDARY, MAX_PER_SCOPE, AssistState
from rsched.engine.loop import hold
from rsched.engine.loop.history import replay_messages
from rsched.engine.loop.runtime import run_routine
from rsched.execution import scripts
from rsched.library.performable import NEVER
from rsched.messages.inbox import file_message
from rsched.runs.transcript import PERFORMED
from rsched.secrets import store
from scripted_endpoint import finish, util, write_file

TS = "20260905-190000"
FAIL = util("nonexistent-util")
CHECK = {"kind": "script", "name": "check", "args": ["--all"]}
SCRIPT = '''"""check — says what is wrong.

usage: check [--all]
net: {net}
secrets: {secrets}
calls: {calls}
"""
'''


def acting_rule(server, slug: str, perform: dict, *, predicate="repeated-failure",
                moment="observation") -> None:
    """A library rule with one assist that performs `perform` at `moment`."""
    home = server.rules_home
    home.mkdir(parents=True, exist_ok=True)
    entry = {"id": "act", "moment": moment, "predicate": predicate, "payload": "action",
             "line": f"read what {slug} found", "perform": perform}
    front = yaml.safe_dump({"tags": ["a", "b", "c"], "assists": [entry]})
    (home / f"{slug}.md").write_text(f"---\n{front}---\n# rule: {slug} — s\nbody of {slug}\n",
                                     encoding="utf-8")


@pytest.fixture
def acting(make_routine, monkeypatch):
    """Makes a routine holding rules that perform `perform`; `ran` is every script really started."""
    ran: list[tuple] = []

    def run_script(home, name, args, **_kw):
        ran.append((name, *args))
        return 0, f"{name} found two broken links", ""

    monkeypatch.setattr(scripts, "run_script", run_script)

    def make(perform=CHECK, *slugs, net="none", secrets="(none)", calls="(none)", **where):
        d = make_routine(slug="actr")
        (d / "scripts").mkdir()
        (d / "scripts" / "check.py").write_text(
            SCRIPT.format(net=net, secrets=secrets, calls=calls), encoding="utf-8")
        server = server_for(d)
        for slug in slugs or ("look-first",):
            acting_rule(server, slug, perform, **where)
        hold_rule(d, list(slugs or ("look-first",)))
        return d, server
    make.ran = ran
    return make


def _performed(run_dir) -> list[dict]:
    return [e["payload"] for e in transcript_events(run_dir)
            if e["type"] == "observation" and e["payload"].get(PERFORMED)]


def _user_messages(call: dict) -> list[str]:
    return [m["content"] for m in call["messages"] if m["role"] == "user"]


# -- it runs, and says whose it was -----------------------------------------------------------


def test_a_rules_script_runs_and_its_result_is_the_next_turns_to_read(acting, scripted):
    """The second failure fires it; the model spends no turn on it and is told the action was not
    its own."""
    d, server = acting()
    ep = scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok" and acting.ran == [("check", "--all")]
    [message] = [m for m in _user_messages(ep.calls[2]) if m.startswith("RULE ACTION")]
    assert "not your action, no turn spent): `script:check --all`" in message
    assert "[RULE look-first — the same call has now failed twice this run]" in message
    assert "read what look-first found" in message and "two broken links" in message
    [row] = _performed(run_dir)
    assert row[PERFORMED]["by"] == "look-first/act" and row["assists"] == ["look-first/act"]
    assert row["exit"] == 0
    # four replies, four turns, and no action of the model's that it did not write
    acted = [e for e in transcript_events(run_dir) if e["type"] == "assistant_action"]
    assert [e["turn"] for e in acted] == [1, 2, 3, 4]
    assert "script" not in {e["payload"]["kind"] for e in acted}


def test_a_boundary_rule_reads_a_rule_when_the_person_speaks(acting, scripted):
    d, server = acting({"kind": "read_rule", "name": "look-first"},
                       predicate="user-corrected", moment="boundary")

    def correcting():
        file_message(d, "always use the short form", via="web")
        return write_file("state/a.txt")

    ep = scripted([correcting, write_file("state/b.txt"), finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    last = _user_messages(ep.calls[1])[-1]
    assert last.startswith("RULE ACTION") and "body of look-first" in last


def test_the_prompt_is_only_appended_to_and_a_replay_rebuilds_it(acting, scripted):
    """The caching contract: every call's messages extend the call before it, and a resumed leg
    renders the performed action in the very words the live one read."""
    d, server = acting()
    ep = scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    for before, after in zip(ep.calls, ep.calls[1:], strict=False):
        assert after["messages"][:len(before["messages"])] == before["messages"]
    replayed = replay_messages(transcript_events(run_dir))[0]
    live = [m for m in ep.calls[-1]["messages"][2:] if "RULE ACTION" in m["content"]]
    assert live and [m for m in replayed if "RULE ACTION" in m["content"]] == live


def test_it_leaves_the_chain_it_fired_in_exactly_as_it_was(acting, scripted):
    """The reply's own actions run, stop and are named as if no rule had acted, and the rule's
    action runs only once they are over."""
    d, server = acting()
    rest = write_file("state/never.txt")
    scripted([FAIL, "\n".join(map(json.dumps, (FAIL, rest))), write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    rows = [e["payload"] for e in transcript_events(run_dir) if e["type"] == "observation"]
    at = next(i for i, p in enumerate(rows) if p.get(PERFORMED))
    [left] = rows[at - 1]["not_executed"]
    assert "never.txt" in json.dumps(left) and "FAILED" in rows[at - 1]["chain_stopped"]
    assert "not_executed" not in rows[at] and not (d / "state" / "never.txt").exists()


# -- it cannot loop, pile up or hurt the run --------------------------------------------------


def test_a_performed_action_fires_nothing_and_counts_as_no_failure(acting, scripted):
    """It performs the very call that failed twice: were it the run's, it would be a third failure
    and set off the second rule at once."""
    d, server = acting({"kind": "util", "name": "nonexistent-util"}, "one")
    ep = scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok" and len(_performed(run_dir)) == 1
    assert prompt_text(ep).count("RULE ACTION") == 1


def test_only_so_many_are_performed_at_one_boundary(acting, scripted):
    d, server = acting(CHECK, "r1", "r2", "r3")
    scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    assert len(_performed(run_dir)) == MAX_PER_BOUNDARY == 2


def test_a_run_has_only_so_many_in_all():
    state, taken = AssistState(), 0
    while state.room_to_perform():
        state.due.append(None)
        taken += len(state.take_due())
    assert taken == MAX_PER_SCOPE


def test_an_engine_failure_is_an_observation_and_the_run_goes_on(acting, scripted, monkeypatch):
    d, server = acting()
    monkeypatch.setattr(perform_mod, "_refusal", lambda *_a: 1 / 0)
    scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert "division by zero" in _performed(run_dir)[0]["error"]


def test_a_resumed_leg_knows_what_was_performed_and_keeps_its_own_holds(acting, scripted):
    """The guard, the count and the hold ledger are read off the record: the rule stays spent, and
    a performed action after a held one is not that action running."""
    d, server = acting()
    scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    row = next(e for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get(PERFORMED))

    loop = SimpleNamespace(assists=AssistState(), holds=set())
    held = {"kind": "reminder_hold", "action": "util:x", "reminders": [{"id": "rem-1"}]}
    events = [{"type": "assistant_action", "turn": 1, "payload": util("x")},
              {"type": "observation", "turn": 1, "payload": held}, row]
    assist.rebuild(loop, events)
    hold.rebuild(loop, events)
    assert loop.assists.fired == {"look-first/act"} and loop.assists.performed == 1
    assert loop.holds == {("reminder", hold.reminder_key("rem-1", "util:x"))}


def test_an_unbound_rules_queued_action_is_dropped(acting, scripted):
    """Unbinding takes a rule's assists with it, one already waiting for the boundary included."""
    d, server = acting()

    def fail_then_unbind():
        atomic_write_json(d / "runs" / TS / "control.json",
                          {"drop_rules": {"slugs": ["look-first"], "ts": "1"}})
        return FAIL

    scripted([FAIL, fail_then_unbind, write_file("state/a.txt"), finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    assert acting.ran == []


# -- what it may not do -----------------------------------------------------------------------


def _refused(acting, scripted, *args, turns=(), **kwargs) -> tuple[str, list[dict]]:
    """The reason a rule's action was not performed, and the run's events. Nothing ran, the run
    ended ok, and nobody was asked anything."""
    d, server = acting(*args, **kwargs)
    ep = scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    events = transcript_events(run_dir)
    [row] = _performed(run_dir)
    assert status == "ok" and row["kind"] == PERFORMED and acting.ran == []
    assert "RULE ACTION (NOT performed)" in prompt_text(ep)
    assert not [e for e in events if e["type"] == "question"]
    return row["error"], events


@pytest.mark.parametrize("kind", NEVER)
def test_a_kind_no_rule_may_perform_is_refused_at_the_moment_too(acting, scripted, monkeypatch,
                                                                 kind):
    """The linter refused it already; a declaration that got past it still does nothing."""
    d, server = acting()
    monkeypatch.setattr(perform_mod, "perform_due", _forcing({"kind": kind}))
    monkeypatch.setattr(route, "dispatch_action", _dispatching_but(kind))
    scripted([write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    assert "never performed" in _performed(run_dir)[0]["error"]


def _forcing(action):
    def due(loop):
        perform_mod.perform(loop, {"say": "s", **action}, point="turn-boundary", source="r/a")
    return due


def _dispatching_but(kind):
    real = route.dispatch_action

    def dispatch(loop, action, ctx):
        assert action["kind"] != kind or action.get("path"), "the forbidden action was dispatched"
        return real(loop, action, ctx)
    return dispatch


def test_a_secret_nobody_decided_about_stops_it_without_a_question(acting, scripted, monkeypatch):
    """A script the model calls would ask; a rule's call puts no question the run did not."""
    monkeypatch.setattr(store, "load_secrets", lambda: {"FTP_KEY": "v-123456"})
    why, _events = _refused(acting, scripted, secrets="FTP_KEY")
    assert "nobody has decided yet" in why and "FTP_KEY" in why


def test_a_script_that_reaches_the_network_is_not_performed(acting, scripted):
    why, _events = _refused(acting, scripted, net="outbound")
    assert "only the run itself may reach out" in why


@pytest.mark.parametrize(("args", "said"), [
    (["send", "hello"], "only the run itself may do"),
    (["read"], "only the run itself may use"),
])
def test_a_channel_to_a_person_is_never_used_even_by_a_routine_that_holds_it(
        acting, scripted, args, said):
    """Holding the permission lets the RUN write to someone; no engine path does it by itself."""
    d, server = acting({"kind": "util", "name": "discord", "args": args})
    _reserve(server, "discord")
    set_capabilities(d, utils=["discord"])
    scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    [row] = _performed(run_dir)
    assert row["kind"] == PERFORMED and said in row["error"]


def test_a_util_the_routine_may_not_call_is_refused_without_sending_the_run_to_ask(
        acting, scripted):
    d, server = acting({"kind": "util", "name": "discord", "args": ["read"]})
    _reserve(server, "discord")
    scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    [row] = _performed(run_dir)
    assert row["error"] == "this routine's permissions do not cover it"


def _reserve(server, name: str) -> None:
    server.permissions_home.mkdir(parents=True, exist_ok=True)
    (server.permissions_home / f"messaging-{name}.md").write_text(
        f"---\ntags: [a, b, c]\nrequires:\n  utils: [{name}]\n---\n"
        f"# permission: {name} — s\nbody\n", encoding="utf-8")


def test_a_command_on_a_machine_is_the_runs_own(acting, scripted):
    why, _events = _refused(acting, scripted, {
        "kind": "util", "name": "remote", "args": ["exec", "box", "--command", "ls"]})
    assert "sends work to a machine" in why


def test_a_util_that_calls_the_machine_util_is_the_runs_own_too(acting, scripted):
    d, server = acting({"kind": "util", "name": "deployer"})
    for name, calls in (("deployer", "remote"), ("remote", "(none)")):
        home = server.libraries_home / "utils" / name
        home.mkdir(parents=True)
        (home / "main.py").write_text(
            SCRIPT.format(net="none", secrets="(none)", calls=calls).replace("check", name),
            encoding="utf-8")
    scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    [row] = _performed(run_dir)
    assert row["kind"] == PERFORMED and "sends work to a machine" in row["error"]


def test_a_file_outside_the_routines_reach_is_not_read(acting, scripted, tmp_path):
    """The file gate is the model's own: the refusal is the result the run reads."""
    (tmp_path / "private.txt").write_text("not yours", encoding="utf-8")
    d, server = acting({"kind": "read_file", "path": str(tmp_path / "private.txt")})
    ep = scripted([FAIL, FAIL, write_file("state/a.txt"), finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    assert "RULE ACTION" in prompt_text(ep) and "not yours" not in prompt_text(ep)


@pytest.mark.parametrize(("arrange", "said"), [
    (lambda loop, _patch: loop.ctx.granted_once.add("util:x"), "a permission given to the run"),
    (lambda loop, _patch: setattr(loop, "_finish_reserved", True), "only a finish may still run"),
    (lambda _loop, patch: (patch.setattr(perform_mod.rootcheck, "run_mode", lambda _c: "any"),
                           patch.setattr(perform_mod.rootcheck, "bound_machines", lambda _c: ["m"]),
                           patch.setattr(perform_mod, "is_root", lambda *_a: True)),
     "checked for risk first"),
])
def test_what_belongs_to_the_run_or_needs_an_approval_stops_it(acting, scripted, monkeypatch,
                                                              arrange, said):
    d, server = acting()
    seen = []

    def due(loop):
        if not seen:
            with monkeypatch.context() as patch:
                arrange(loop, patch)
                seen.append(perform_mod.perform(loop, {"say": "s", **CHECK},
                                                point="turn-boundary", source="r/a"))
            loop.ctx.granted_once.clear()
            loop._finish_reserved = False

    monkeypatch.setattr(perform_mod, "perform_due", due)
    scripted([write_file("state/a.txt"), finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    assert said in seen[0]["error"] and acting.ran == []


def test_a_stop_meant_for_the_turns_own_call_runs_no_script_for_a_rule(acting, scripted):
    """The operator's stop names a turn, and the rule's action comes before the next one opens."""
    d, server = acting()

    def fail_and_be_stopped():
        atomic_write_json(d / "runs" / TS / "control.json", {"cancel_action": 2, "ts": "1"})
        return FAIL

    scripted([FAIL, fail_and_be_stopped, write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    [row] = _performed(run_dir)
    assert "stopped a call of this turn" in row["error"] and acting.ran == []


def test_a_run_that_did_nothing_itself_may_not_finish_on_a_rules_action(acting, scripted):
    d, server = acting()
    perform_first = {"kind": "read_rule", "name": "look-first"}
    acting_rule(server, "look-first", perform_first, predicate="outcome-questioned",
                moment="boundary")
    file_message(d, "there are no replies at all", via="web")
    scripted([finish(), write_file("state/a.txt"), finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    assert len(_performed(run_dir)) == 1
    deferred = [e["payload"] for e in transcript_events(run_dir) if e["type"] == "observation"
                and e["payload"]["kind"] == "finish"]
    assert "you have not executed a single action" in deferred[0]["message"]
