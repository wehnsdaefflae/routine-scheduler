"""The playground layer changes nothing for a run that did not ask for it, never raises into a turn,
and tells a conversation that opted in what its experiments found. The scoring and stores under it
are the engine's own notions of a match and of a condition."""

from __future__ import annotations

import json
from types import SimpleNamespace

import yaml

from rsched.engine.actions.canon import canon
from rsched.engine.loop.runtime import run_routine
from rsched.engine.memory import recall
from rsched.playground import features, runtime, scoring, stores
from rsched.playground.scoring import LexicalBackend
from rsched.playground.stores import Condition
from scripted_endpoint import finish
from scripted_run import TS, probe, scripted_server


def test_the_lexical_baseline_is_the_engines_own_tokenizer():
    """`scoring` copies the tokenizer of memory recall on purpose; the baseline measures the engine
    only while the two agree."""
    assert scoring.STOPWORDS == recall._STOPWORDS
    assert scoring.MIN_TOKEN == recall._MIN_TOKEN
    for text in ("read the state file", "A utIl-call: write_file json.py", "", "a an the"):
        assert scoring.tokens(text) == recall._tokens(text)


class _Ctx:
    def __init__(self, routine, run_dir):
        self.routine = routine
        self.run_dir = run_dir
        self.turn = 7


class _Routine:
    def __init__(self, directory):
        self.dir = directory


class _Loop:
    def __init__(self, routine, run_dir, server=None):
        self.ctx = _Ctx(routine, run_dir)
        self.ctx.server = server


def _conversation(tmp_path, block=None):
    """A conversation dir whose routine.yaml carries `block` as its playground: key."""
    conv = tmp_path / "conv"
    (conv / "runs" / "20260101-000000").mkdir(parents=True)
    raw = {"slug": "conv", "kind": "conversation"}
    if block is not None:
        raw["playground"] = block
    (conv / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return conv


def test_a_conversation_without_the_block_enables_nothing(tmp_path):
    conv = _conversation(tmp_path)
    assert features.enabled_features(_Routine(conv)) == []


def test_the_block_must_say_on(tmp_path):
    """Features listed without `on` are off."""
    conv = _conversation(tmp_path, {"features": ["util-hint"]})
    assert features.enabled_features(_Routine(conv)) == []


def test_an_enabled_conversation_gets_its_features(tmp_path):
    conv = _conversation(tmp_path, {"on": True, "features": ["util-hint", "memory-hint"]})
    got = [f.slug for f in features.enabled_features(_Routine(conv))]
    assert got == ["util-hint", "memory-hint"]


def test_an_unknown_feature_slug_is_ignored_not_fatal(tmp_path):
    """A conversation written by a newer build must stay usable on an older one."""
    conv = _conversation(tmp_path, {"on": True, "features": ["util-hint", "from-the-future"]})
    assert [f.slug for f in features.enabled_features(_Routine(conv))] == ["util-hint"]


def test_a_malformed_block_leaves_the_run_as_production(tmp_path):
    conv = _conversation(tmp_path)
    (conv / "routine.yaml").write_text("playground: [this is not a mapping]\n", encoding="utf-8")
    assert features.enabled_features(_Routine(conv)) == []


def test_the_engine_seam_adds_nothing_for_a_production_run(tmp_path):
    conv = _conversation(tmp_path)
    loop = _Loop(_Routine(conv), conv / "runs" / "20260101-000000")
    out = runtime.at_observation(loop, {"kind": "shell", "say": "listing the repo",
                                        "command": "ls"}, {"kind": "shell", "exit": 0}, canon)
    assert out == ""


def test_the_seam_never_raises_into_a_turn(tmp_path):
    """A broken experiment degrades to production behaviour instead of ending a conversation."""
    class _Exploding:
        @property
        def dir(self):
            raise RuntimeError("boom")

    loop = _Loop(_Exploding(), tmp_path)
    assert runtime.at_observation(loop, {"kind": "shell", "say": "x"}, {"kind": "shell"},
                                  canon) == ""


def test_the_query_recipe_reads_the_components_it_names():
    """`A+O` must carry the action AND the observation, and `R` the run's own prose."""
    action = {"kind": "shell", "command": "ffmpeg -i clip.mp4", "say": "extracting a frame"}
    obs = {"kind": "shell", "exit": 1, "stderr": "ffmpeg: command not found"}
    evidential = features.query_text("A+O", action, obs, canon)
    assert "ffmpeg" in evidential
    assert "command not found" in evidential
    assert "extracting a frame" not in evidential
    assert features.query_text("R", action, obs, canon) == "extracting a frame"


def test_r_and_i_are_the_same_text_until_the_intent_field_exists():
    """An action has no separate intention field, so the two recipes read one signal; the
    `intent-field` experiment is what makes them differ."""
    action = {"kind": "util", "name": "mail", "say": "sending the digest"}
    assert (features.query_text("R", action, {}, canon)
            == features.query_text("I", action, {}, canon))


def test_an_opted_in_run_is_told_once_and_the_firing_is_logged(tmp_path):
    """The opted-in path end to end: a manual turn names the util whose condition matches, the
    standing instruction rides once, each is recorded beside the run, and both stay quiet on the
    next observation — the hint through its cooldown, the instruction for the rest of the run.
    What the layer remembers belongs to the run: a second loop starts clean."""
    util = tmp_path / "lib" / "utils" / "sender"
    util.mkdir(parents=True)
    util.joinpath("main.py").write_text(
        '"""sender — deliver a message somewhere.\n\nusage:\n  gu sender send ADDRESS\n"""\n',
        encoding="utf-8")
    conv = _conversation(tmp_path, {"on": True, "features": ["util-hint", "intent-field"],
                                    "min_score": 0.1})
    server = SimpleNamespace(libraries_home=tmp_path / "lib", routines_home=tmp_path / "none")
    run_dir = conv / "runs" / "20260101-000000"
    action = {"kind": "shell", "command": "deliver message", "say": "sending by hand"}
    obs = {"kind": "shell", "exit": 0}

    loop = _Loop(_Routine(conv), run_dir, server)
    first = runtime.at_observation(loop, action, obs, canon)
    assert "[PLAYGROUND · util-hint]" in first
    assert "`sender`" in first
    assert "[PLAYGROUND · intent-field]" in first
    assert runtime.at_observation(loop, action, obs, canon) == ""
    rows = [json.loads(line) for line in
            features.firings_path(run_dir).read_text(encoding="utf-8").splitlines()]
    assert [(r["feature"], r["kind"]) for r in rows] == [("util-hint", "fired"),
                                                          ("intent-field", "standing")]
    assert rows[0]["hit"]["ident"] == "sender"
    assert rows[0]["turn"] == 7

    assert "[PLAYGROUND · util-hint]" in runtime.at_observation(
        _Loop(_Routine(conv), run_dir, server), action, obs, canon)


def test_stores_read_conditions_not_payloads(tmp_path):
    """A util's condition is its summary and usage, never its source."""
    lib = tmp_path / "lib" / "utils" / "sender"
    lib.mkdir(parents=True)
    lib.joinpath("main.py").write_text(
        '"""sender — deliver a message somewhere.\n\n'
        'usage:\n  gu sender send ADDRESS\n\ntags: email, chat\n"""\n'
        'SECRET_CONSTANT = "do-not-index-me"\n', encoding="utf-8")
    got = stores.utils(tmp_path / "lib")
    assert len(got) == 1
    assert "deliver a message somewhere" in got[0].condition
    assert "gu sender send" in got[0].condition
    assert "do-not-index-me" not in got[0].condition


def test_memory_conditions_come_from_the_engine_owned_index(tmp_path):
    """The `about` line is the condition — it already states when to consult the note."""
    mem = tmp_path / "routines" / "alpha" / ".memory"
    mem.mkdir(parents=True)
    mem.joinpath("INDEX.md").write_text(
        "- quirks.md: The two things that break on this host. Consult BEFORE deploying."
        " · run-verified 2026-01-01\n", encoding="utf-8")
    got = stores.memory(tmp_path / "routines")
    assert len(got) == 1
    assert got[0].owner == "alpha"
    assert got[0].ident == "quirks"
    assert "run-verified" not in got[0].condition
    assert "run-verified" in got[0].detail


def test_reminder_conditions_are_the_consequence_not_the_regex(tmp_path):
    """Indexing the regex would be circular: it is the mechanism being compared against."""
    gdir = tmp_path / "lib" / "reminders"
    gdir.mkdir(parents=True)
    gdir.joinpath("rem-1.json").write_text(json.dumps({
        "id": "rem-1", "regex": "^util:fs-ops mv ", "description": "a move can orphan a file",
    }), encoding="utf-8")
    got = stores.reminders(tmp_path / "lib", tmp_path / "none")
    assert len(got) == 1
    assert got[0].condition == "a move can orphan a file"
    assert "fs-ops" not in got[0].condition
    assert got[0].owner == ""      # global: the blast radius a firing records


def test_lexical_ranking_normalizes_by_query_length():
    """Scores have to be comparable across recipes of very different sizes."""
    conditions = [Condition(store="utils", ident="mail", condition="send an email message")]
    short = LexicalBackend().rank("send email", conditions, 3)
    padded = LexicalBackend().rank(
        "send email " + " ".join(f"word{i}" for i in range(40)), conditions, 3)
    assert short and padded
    assert short[0].score > padded[0].score


def test_the_floor_is_per_conversation(tmp_path):
    """No single threshold separates true hits from coincidence, so the floor is a dial."""
    conv = _conversation(tmp_path, {"on": True, "features": ["util-hint"], "min_score": 1.05})
    assert features.min_score(_Routine(conv)) == 1.05
    plain = _conversation(tmp_path / "other", {"on": True, "features": []})
    assert features.min_score(_Routine(plain)) == features.MIN_SCORE


def test_a_true_positive_lands_below_the_default_floor():
    """The right util is ranked first and the default floor still withholds it: a known property of
    the default, not a wanted one."""
    conditions = [Condition(store="utils", ident="mail", condition=(
        "mail everything about a MAILBOX account (Gmail or FAU): list, read, attachments, "
        "draft, mark, delete/trash, filters, send. email, inbox, communication, send, smtp"))]
    hits = LexicalBackend().rank(
        "shell: python3 -c import smtplib sendmail email body shell sent email", conditions, 3)
    assert hits and hits[0].ident == "mail"
    assert hits[0].score < features.MIN_SCORE


def test_lexical_matching_is_brittle_on_morphology():
    """The baseline's known ceiling: `email` does not match `mail`, nor `smtplib` `smtp`."""
    conditions = [Condition(store="utils", ident="mail",
                            condition="mail everything about a mailbox account: send smtp")]
    assert LexicalBackend().rank("sending email with smtplib", conditions, 3) == []


def test_a_real_run_asks_the_layer_after_its_actions(make_routine, scripted):
    """The engine's own turn reaches the layer: an opted-in run reads the experiment's line in its next
    observation, and the same run without the block does not."""
    def last_prompt(slug: str, **block) -> str:
        routine = make_routine(slug=slug)
        path = routine / "routine.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        path.write_text(yaml.safe_dump({**config, **block}), encoding="utf-8")
        endpoint = scripted([probe(), finish()])
        assert run_routine(routine, scripted_server(routine), run_ts=TS)[0] == "ok"
        return json.dumps(endpoint.calls[-1]["messages"], ensure_ascii=False)

    opted_in = last_prompt("opted-in", playground={"on": True, "features": ["intent-field"]})
    assert "[PLAYGROUND · intent-field]" in opted_in
    assert "PLAYGROUND" not in last_prompt("production")
