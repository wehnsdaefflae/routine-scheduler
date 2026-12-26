"""The gate a stored secret passes before a util or script receives it: undecided asks once, granted
injects, declined withholds that one name and lets the call run, and no refusal lists a name."""

from __future__ import annotations

import pytest

from helpers import routine_yaml, server_for, transcript_events
from media_ctx import described, vision_ctx
from request_loops import answer_when_asked
from rsched.core.paths import atomic_write_json, atomic_write_yaml
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.render import format_observation
from rsched.execution import childenv, utils_run
from rsched.secrets import store as secrets_mod
from rsched.utils import calltree, library
from scripted_endpoint import finish, util

TS = "20260708-070000"
#: One util declares both: a credential the user granted and one they declined.
GRANTED, DECLINED = "GMAIL_APP_PASSWORD", "FAU_PASSWORD"
STORE = {GRANTED: "gmail-secret-value", DECLINED: "fau-secret-value"}
MAIL = util("mail", ["--account", "default"])


@pytest.fixture
def calls(monkeypatch) -> list[dict]:
    """`mail` is installed and declares both credentials as required; every dispatched call is
    recorded here with the exact set of names it was told to withhold."""
    made: list[dict] = []

    def record(home, name, args, withhold_secrets=None, **_kw):
        made.append({"name": name, "args": list(args), "withhold": set(withhold_secrets or ())})
        return 0, "ran", ""

    monkeypatch.setattr(utils_run, "run_util", record)
    monkeypatch.setattr(library, "exists", lambda _home, _name: True)
    _declares(monkeypatch, {GRANTED, DECLINED})
    monkeypatch.setattr(secrets_mod, "load_secrets", lambda: dict(STORE))
    return made


def _declares(monkeypatch, names: set[str], *, optional: frozenset[str] = frozenset()) -> None:
    monkeypatch.setattr(calltree, "util_needs", lambda _home, _name: calltree.UtilNeeds(
        set(names), False, set(optional), True, ()))


def _granting(make_routine, slug: str, rows: dict[str, bool], **fields):
    """A routine whose `grants:` maps each secret name to the recorded decision."""
    d = make_routine(slug=slug, **fields)
    atomic_write_yaml(d / "routine.yaml", {
        **routine_yaml(d), "grants": {f"secret:{name}": yes for name, yes in rows.items()}})
    return d


def _of(run_dir, event: str) -> list[dict]:
    return [e["payload"] for e in transcript_events(run_dir) if e["type"] == event]


def _util_obs(run_dir) -> dict:
    return next(p for p in _of(run_dir, "observation") if p.get("kind") == "util")


# ---- undecided: one question, covering the run ---------------------------------------------


def test_an_undecided_secret_files_one_request_that_covers_the_run(
        make_routine, scripted, monkeypatch, calls):
    """The first call declaring the secret files one blocking access request; an allow-now runs it
    and covers every later call of this run. Nothing is persisted: a forever decision is the web
    layer's write."""
    _declares(monkeypatch, {DECLINED})
    d = make_routine(slug="secgate", budgets={"ask_timeout_min": 1})
    waiting = answer_when_asked(d, {"decision": "allow_now", "text": "allow now"})
    scripted([MAIL, MAIL, finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    waiting.join()
    assert status == "ok"
    [question] = _of(run_dir, "question")
    assert question["type"] == "request" and question["request"] == [f"secret:{DECLINED}"]
    assert _of(run_dir, "answer")[0]["decision"] == "allow_now"
    assert [c["withhold"] for c in calls] == [set(), set()]     # both ran, on one decision
    assert not routine_yaml(d).get("grants")


def test_an_unanswered_request_leaves_the_call_undone(make_routine, scripted, calls):
    """Nobody answering is not a decline, so the call does not run and nothing is handed over."""
    d = _granting(make_routine, "mailwait", {GRANTED: True}, budgets={"ask_timeout_min": 0})
    scripted([MAIL, finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert calls == []
    obs = _util_obs(run_dir)
    assert obs["pending_secrets"] == [DECLINED] and "exit" not in obs


def test_an_optional_secret_is_never_asked_about_and_is_withheld(
        make_routine, scripted, monkeypatch, calls):
    """A `?` declaration never blocks the call: the undecided name is withheld and the observation
    says which, so a call that turns out to need it can request it."""
    _declares(monkeypatch, {DECLINED}, optional=frozenset({DECLINED}))
    d = make_routine(slug="optsec")
    scripted([MAIL, finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert _of(run_dir, "question") == []
    assert [c["withhold"] for c in calls] == [{DECLINED}]
    assert _util_obs(run_dir)["withheld_optional"] == {"undecided": [DECLINED], "denied": 0}


# ---- decided: injected or withheld, never asked again ----------------------------------------


def test_a_recorded_grant_runs_the_call_without_asking(make_routine, scripted, calls):
    d = _granting(make_routine, "secgate2", {GRANTED: True, DECLINED: True})
    scripted([MAIL, finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert _of(run_dir, "question") == []
    assert [c["withhold"] for c in calls] == [set()]


def test_a_declined_secret_is_withheld_and_the_call_runs(make_routine, scripted, calls):
    """A decline withholds that one name: refusing the whole util would disable every call of it,
    including those needing only the granted credential."""
    d = _granting(make_routine, "mailgate", {GRANTED: True, DECLINED: False})
    scripted([MAIL, finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert calls == [{"name": "mail", "args": ["--account", "default"], "withhold": {DECLINED}}]
    obs = _util_obs(run_dir)
    assert obs["exit"] == 0 and obs["withheld_declined"] == 1
    assert "declined_secrets" not in obs, "that key says the call did NOT run"
    assert _of(run_dir, "question") == []


def test_a_util_slash_command_passes_the_same_gate(make_routine, scripted, calls):
    """The user's `/util` takes the model's route, so a declined secret does not reach the util
    the chat ran either."""
    d = _granting(make_routine, "seccmd", {GRANTED: True, DECLINED: False})
    atomic_write_json(d / "inbox" / "msg-1.json",
                      {"text": "/util mail", "command": True, "ts": "t1", "via": "web"})
    scripted([finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    obs = next(p for p in _of(run_dir, "observation") if p.get("user_command"))
    assert obs["withheld_declined"] == 1
    assert [c["withhold"] for c in calls] == [{DECLINED}]


def test_a_declined_value_cannot_reach_the_child_env(make_routine, scripted, calls):
    """The engine hands the declined name to the runner's `withhold_secrets`, and `scoped_env`,
    the one gate every jailed subprocess's environment goes through, drops exactly that name."""
    d = _granting(make_routine, "mailenv", {GRANTED: True, DECLINED: False})
    scripted([MAIL, finish()])
    run_routine(d, server_for(d), run_ts=TS)
    env = childenv.scoped_env({GRANTED, DECLINED}, withhold=calls[0]["withhold"])
    assert DECLINED not in env and STORE[DECLINED] not in env.values()
    assert env[GRANTED] == STORE[GRANTED]


def test_what_the_model_reads_lists_no_declined_name(make_routine, scripted, calls):
    """A denial carries a count and the repair route, never the names the user just protected."""
    d = _granting(make_routine, "mailmute", {GRANTED: False, DECLINED: False})
    scripted([MAIL, finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert calls[0]["withhold"] == {GRANTED, DECLINED}
    obs = _util_obs(run_dir)
    assert obs["withheld_declined"] == 2
    rendered = format_observation(obs)
    assert GRANTED not in rendered and DECLINED not in rendered
    assert "2 required secrets" in rendered and "declined" in rendered
    assert "routine page" in rendered          # so an auth failure inside the util is no mystery


def test_a_decline_at_the_ask_withholds_as_a_recorded_one_does(make_routine, scripted, calls):
    """The same user intent as a `grants:` false row, so the call proceeds without the secret and
    the observation still names none."""
    d = _granting(make_routine, "mailask", {GRANTED: True}, budgets={"ask_timeout_min": 1})
    waiting = answer_when_asked(d, {"decision": "deny_forever", "text": "no"})
    scripted([MAIL, finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    waiting.join()
    assert status == "ok"
    assert [c["withhold"] for c in calls] == [{DECLINED}]
    obs = _util_obs(run_dir)
    assert obs["withheld_declined"] == 1 and obs["exit"] == 0
    assert DECLINED not in format_observation(obs)


def test_a_declined_secret_a_script_declares_is_withheld_too(make_routine, scripted, monkeypatch):
    """The routine's own scripts/ pass the same gate, so a script runs without the declined name."""
    from rsched.execution import scripts as scripts_mod

    handed: list[dict] = []

    def record(_home, _name, _args, env_secrets=None, **_kw):
        handed.append(dict(env_secrets or {}))
        return 0, "ran", ""

    monkeypatch.setattr(secrets_mod, "load_secrets", lambda: dict(STORE))
    monkeypatch.setattr(scripts_mod, "needs",
                        lambda _home, _name, _lib: ({GRANTED, DECLINED}, "none", set()))
    monkeypatch.setattr(scripts_mod, "run_script", record)
    d = _granting(make_routine, "scriptgate", {GRANTED: True, DECLINED: False})
    (d / "scripts").mkdir(exist_ok=True)
    (d / "scripts" / "probe.py").write_text(
        '"""probe — fixture.\n\nusage: probe\nnet: none\n'
        f'secrets: {GRANTED}, {DECLINED}\n"""\nprint("ok")\n', encoding="utf-8")
    scripted([{"say": "run it", "kind": "script", "name": "probe", "args": []}, finish()])
    status, _run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    [env] = handed
    assert DECLINED not in env and env.get(GRANTED) == STORE[GRANTED]


# ---- a decline holds whatever store has the value -------------------------------------------


@pytest.mark.parametrize("optional", [False, True], ids=["required", "optional"])
def test_a_declined_credential_only_the_daemon_holds_is_withheld_from_a_util(
        make_routine, scripted, calls, monkeypatch, optional):
    """No store holds it, so nobody is asked about it; a decline on record still stands."""
    monkeypatch.setattr(secrets_mod, "load_secrets", dict)
    monkeypatch.setenv(GRANTED, "daemon-value")
    monkeypatch.setenv(DECLINED, "daemon-value")
    _declares(monkeypatch, {GRANTED, DECLINED},
              optional=frozenset({GRANTED, DECLINED} if optional else ()))
    d = _granting(make_routine, "maildaemon", {DECLINED: False})
    scripted([MAIL, finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok" and _of(run_dir, "question") == []
    assert [c["withhold"] for c in calls] == [{DECLINED}]
    obs = _util_obs(run_dir)
    assert (obs["withheld_optional"]["denied"] if optional else obs["withheld_declined"]) == 1


# ---- the engine's own call refuses where the run's is withheld from --------------------------


def test_the_engines_own_call_refuses_where_the_runs_is_withheld_from(tmp_path, monkeypatch):
    """One declined row, one declaring util, two meanings: a call the engine chose to make is
    refused, a call the run chose runs without the name (D213)."""
    from rsched.engine.asks.exposure import withheld_for_util
    from rsched.engine.files import mediaops

    ctx = vision_ctx(tmp_path, monkeypatch, grants={"secret:VISION_KEY": False})
    monkeypatch.setattr(secrets_mod, "load_secrets", lambda: {"VISION_KEY": "central-value"})
    ran: list = []
    monkeypatch.setattr(utils_run, "run_util", lambda *_a, **k: ran.append(k) or described("seen"))
    refusal = mediaops.vision_describe(ctx, "/x.png", "?")
    assert ran == []
    assert refusal.startswith("error: the user declined exposing 1 secret the vision")
    assert "VISION_KEY" not in refusal
    assert "engine chose this call" in refusal and "withheld" in refusal      # …and says why
    withheld = withheld_for_util(ctx, "vision")
    assert withheld.declined == ("VISION_KEY",) and withheld.names == {"VISION_KEY"}
    assert withheld.note(ctx) == {"withheld_declined": 1}


def test_the_engines_own_call_honours_a_decline_of_the_daemons_credential(tmp_path, monkeypatch):
    from rsched.engine.files import mediaops

    ctx = vision_ctx(tmp_path, monkeypatch, grants={"secret:VISION_KEY": False})
    monkeypatch.setattr(secrets_mod, "load_secrets", dict)
    monkeypatch.setenv("VISION_KEY", "daemon-value")
    ran: list = []
    monkeypatch.setattr(utils_run, "run_util", lambda *_a, **k: ran.append(k) or described("seen"))
    assert "declined exposing 1 secret" in mediaops.vision_describe(ctx, "/x.png", "?")
    assert ran == []
