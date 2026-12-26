"""Every request that edits a routine's config: `routine.yaml` or `tuning.yaml` is replaced whole,
committed alone, and announced to a live run. A run writes neither, so these are its only writers.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
import yaml

from decision_builders import (
    access_request,
    bare_conversation,
    conversation_server,
    pending_question,
)
from rsched.core.paths import read_json
from rsched.git import libgit
from rsched.messages import pending
from rsched.permissions import rootmodes
from rsched.runs import retirement
from rsched.settings import configflow
from rsched.web.routines.config_write import commit_config
from run_builders import mk_run
from servers import authed_client

TS = "20260105-080000"
PAGE = "/api/routines/apir"


def _patch(**body):
    return lambda client, _d: client.patch(PAGE, json=body)


def _accept(**changes):
    return lambda client, _d: client.post(f"{PAGE}/settings", json={"changes": changes})


def _save_as(client, _d):
    return client.post(f"{PAGE}/patterns", json={"title": "Weekly", "summary": "a weekly job",
                                                 "fields": ["budgets"]})


def _follow_pattern(d):
    """Have the routine follow a library pattern, committed, before the request."""
    home = d.parents[1] / "library" / "patterns"
    home.mkdir(parents=True, exist_ok=True)
    (home / "weekly.yaml").write_text("title: [", encoding="utf-8")
    raw = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    (d / "routine.yaml").write_text(yaml.safe_dump({**raw, "pattern": "weekly"}),
                                    encoding="utf-8")
    libgit.git(d, "commit", "-qam", "follow")


def _drop_pattern(client, _d):
    return client.delete("/api/patterns/weekly")


def _allow_forever(client, d):
    access_request(d, "secret:NTFY_URL")
    return client.post("/api/questions/q-1/answer", json={"decision": "allow_forever"})


def _root_check_off(client, d):
    pending_question(d, type=rootmodes.QTYPE, options=rootmodes.options("remote"))
    return client.post("/api/questions/q-1/answer",
                       json={"text": rootmodes.option("off", "general")})


def _retire(client, _d):
    rec = pending.queue(client.app.state.server, kind=retirement.KIND, routine="apir",
                        run_id="", fields={}, summary="reached")
    return client.post(f"/api/pending-creations/{rec['id']}/materialize", json={})


#: name: (the request, the fields it changes, the values a live run is sent, the file it lands in)
WRITES = {
    "patch of a live field": (_patch(budgets={"max_turns": 5}), ["budgets"],
                              {"budgets": {"max_turns": 5}}, "routine.yaml"),
    "patch of a next-run field": (_patch(description="new"), ["description"],
                                  {"description": "new"}, "routine.yaml"),
    "patch of a binding": (_patch(connections={"notion": "acme"}), ["connections"],
                           {"connections": {"notion": "acme"}}, "routine.yaml"),
    "patch of tuning alone": (_patch(oversight_turns=40), ["oversight_turns"],
                              {"oversight_turns": 40}, "tuning.yaml"),
    "settings accept": (_accept(tags=["media"]), ["tags"], None, "routine.yaml"),
    "accept of triggers": (_accept(triggers=[{"type": "webhook", "cooldown_s": 60}]),
                           ["triggers"], None, "routine.yaml"),
    "save as pattern": (_save_as, ["pattern"], {"pattern": "weekly"}, "routine.yaml"),
    "delete its pattern": (_drop_pattern, ["pattern"], {}, "routine.yaml"),
    "access allowed forever": (_allow_forever, ["grants"], {"grants": {"secret:NTFY_URL": True}},
                               "routine.yaml"),
    "retirement confirmed": (_retire, ["enabled"], {"enabled": False}, "routine.yaml"),
    "root check from now on": (_root_check_off, ["root_check"], None, "routine.yaml"),
}

#: name: what the routine must already hold for that request to change anything
PREPARE = {"delete its pattern": _follow_pattern}


@pytest.fixture
def routine(tmp_path, make_routine):
    """(client, dir) of a routine kept in git, as every scaffolded one is."""
    d = make_routine(slug="apir")
    libgit.init_repo(d, first_commit="init")
    with authed_client(conversation_server(tmp_path)) as client:
        yield client, d


class Replaced:
    """Holds a second name for each file as it stood: a writer that edits in place changes what
    that name reads, a writer that replaces the file does not."""

    def __init__(self, folder, *names):
        self.files = [(folder / n, folder.parent.parent / f"held-{n}") for n in names]
        for path, held in self.files:
            os.link(path, held)
        self.before = [held.read_bytes() for _, held in self.files]

    def check(self):
        for (path, held), before in zip(self.files, self.before, strict=True):
            assert held.read_bytes() == before
            assert [p.name for p in path.parent.glob(f"*{path.name}*")] == [path.name]


@pytest.mark.parametrize("name", WRITES)
def test_an_edit_replaces_the_file_whole_and_commits_it_alone(routine, name):
    """An engine loads the file mid-write, so a torn one is a broken run; and a run's own files
    lie beside it uncommitted, which belong to the run's autocommit."""
    client, d = routine
    send, fields, values, landed = WRITES[name]
    (d / "tuning.yaml").write_text("deliberation: standard\n", encoding="utf-8")
    libgit.git(d, "add", "tuning.yaml")
    libgit.git(d, "commit", "-qm", "tuning")
    PREPARE.get(name, lambda _d: None)(d)
    (d / "state" / "samples.jsonl").write_text("{}\n", encoding="utf-8")
    old = Replaced(d, "routine.yaml", "tuning.yaml")
    before = yaml.safe_load((d / landed).read_text(encoding="utf-8"))
    head = libgit.git(d, "rev-parse", "HEAD").stdout

    answer = send(client, d)

    assert answer.status_code == 200, answer.text
    after = yaml.safe_load((d / landed).read_text(encoding="utf-8"))
    assert [k for k in fields if before.get(k) == after.get(k)] == []
    for key, sent in (values or {}).items():
        held = {k: after[key][k] for k in sent} if isinstance(sent, dict) else after[key]
        assert held == sent
    old.check()
    assert libgit.git(d, "rev-parse", "HEAD~1").stdout == head
    assert libgit.git(d, "show", "--name-only", "--format=", "HEAD").stdout.split() == [landed]
    assert libgit.git(d, "status", "--porcelain", landed).stdout == ""
    assert "state/" in libgit.git(d, "status", "--porcelain").stdout


@pytest.mark.parametrize("name", [n for n, row in WRITES.items() if row[2] is not None])
def test_a_live_run_is_told_every_field_that_moved(routine, name):
    """The signal names all of them and the engine sorts them: `configflow` says which it adopts
    at the next turn and which it only tells the run to expect."""
    client, d = routine
    send, fields, values, _landed = WRITES[name]
    PREPARE.get(name, lambda _d: None)(d)
    run = mk_run(d, TS, "running")
    assert send(client, d).status_code == 200
    change = read_json(run / "control.json")["config_change"]
    assert change["fields"] == fields
    assert change["values"] == values
    assert set(fields) <= set(configflow.CLASSIFICATION)


def test_an_edit_with_no_live_run_signals_nobody(routine):
    client, d = routine
    ended = mk_run(d, TS, "finished")
    out = client.patch(PAGE, json={"description": "new"}).json()
    assert "told_live_run" not in out
    assert not (ended / "control.json").exists()


@pytest.mark.parametrize(("body", "named"), [
    ({"connections": {"bogus": "x"}}, "bogus"),
    ({"description": "new", "rules": ["no-such-rule"]}, "no-such-rule"),
    ({"description": "new", "pattern": "no-such-pattern"}, "no-such-pattern"),
    ({"tags": ["media"], "oversight_turns": 1}, "oversight_turns"),
], ids=["provider", "rule", "pattern", "tuning"])
def test_a_refused_edit_changes_no_file_and_commits_nothing(routine, body, named):
    """A patch is judged whole before its first write, so the good half never lands alone; the
    refusal names what is wrong."""
    client, d = routine
    head = libgit.git(d, "rev-parse", "HEAD").stdout
    before = (d / "routine.yaml").read_bytes()
    refused = client.patch(PAGE, json=body)
    assert refused.status_code == 400
    assert named in refused.text
    assert (d / "routine.yaml").read_bytes() == before
    assert not (d / "tuning.yaml").exists()
    assert libgit.git(d, "rev-parse", "HEAD").stdout == head


def test_a_commit_of_the_config_leaves_a_runs_files_alone(tmp_path):
    """A run's state swept into a config commit would ride the wrong message past the
    autocommit's size ceiling."""
    d = tmp_path / "r"
    d.mkdir()
    (d / "routine.yaml").write_text("slug: r\n", encoding="utf-8")
    libgit.init_repo(d, first_commit="init")
    (d / "routine.yaml").write_text("slug: r\nrules: [x]\n", encoding="utf-8")
    (d / "state").mkdir()
    (d / "state" / "samples.jsonl").write_text("{}\n", encoding="utf-8")
    commit_config(SimpleNamespace(routines_home=tmp_path), d, "routine.yaml edit via web (rules)")
    changed = libgit.git(d, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert changed == ["routine.yaml"]
    assert libgit.git(d, "status", "--porcelain").stdout.strip() == "?? state/"


#: name: (method, path below the conversation, body, the fields a reply in flight is told)
CONVERSATION_WRITES = {
    "patch": ("PATCH", "", {"title": "Renamed", "budgets": {"max_turns": 5}},
              ["title", "budgets"]),
    "permissions": ("PUT", "/permissions", {"active": ["shell", "no-such-doc"]},
                    ["permissions", "capabilities"]),
    "denial lifted": ("POST", "/declined/clear", {"entity": "util:signal"}, ["grants"]),
    "grant withdrawn": ("POST", "/grants/clear", {"entity": "secret:NTFY_URL"}, ["grants"]),
    "secret exposed": ("PUT", "/secret-exposure", {"name": "OTHER", "expose": True}, ["grants"]),
}


@pytest.mark.parametrize("name", CONVERSATION_WRITES)
def test_a_conversation_edit_replaces_the_file_and_tells_the_reply(routine, tmp_path, name):
    """A conversation has no repo, so the file and the signal are the whole write."""
    client, _d = routine
    method, path, body, fields = CONVERSATION_WRITES[name]
    conv = bare_conversation(tmp_path / "conversations",
                             grants={"util:signal": False, "secret:NTFY_URL": True})
    run = mk_run(conv, TS, "running")
    old = Replaced(conv, "routine.yaml")
    answer = client.request(method, f"/api/conversations/{conv.name}{path}", json=body)
    assert answer.status_code == 200, answer.text
    assert answer.json()["told_live_run"] is True
    old.check()
    assert (conv / "routine.yaml").read_bytes() != old.before[0]
    change = read_json(run / "control.json")["config_change"]
    assert change["fields"] == fields
    assert set(change["values"]) == set(fields)
    if name == "permissions":     # what the save came to, not what was asked for
        assert change["values"]["permissions"] == answer.json()["active"]
