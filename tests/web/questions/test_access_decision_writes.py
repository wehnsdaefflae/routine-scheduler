"""Which answers write the asker's config: the two forever-decisions on an access request, a root
warning's "from now on", and nothing else. A decision for now or for one use lives in the answer file, for the run that asked.
"""

from __future__ import annotations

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
from rsched.permissions import entities, rootmodes
from run_builders import mk_run
from servers import authed_client

#: One entity of every class that can be asked for once.
ONCE = {"action": "action:shell", "util": "util:discord", "secret": "secret:NTFY_URL",
        "fs-read": "fs-read:~/data", "fs-write": "fs-write:~/data", "runs": "runs:all"}


@pytest.fixture(params=["routine", "conversation"])
def asker(request, tmp_path, make_routine):
    """(client, dir) of a routine kept in git, then of a conversation, which has no repo."""
    server = conversation_server(tmp_path)
    if request.param == "routine":
        d = make_routine(slug="asker")
        libgit.init_repo(d, first_commit="init")
    else:
        d = bare_conversation(server.conversations_home)
    with authed_client(server) as client:
        rescans = []
        real = client.app.state.scheduler.rescan
        client.app.state.scheduler.rescan = lambda: (rescans.append(1), real())[1]
        yield client, d, rescans


def _decide(client, decision, qid="q-1"):
    return client.post(f"/api/questions/{qid}/answer", json={"decision": decision})


def _head(d) -> str:
    return (libgit.git(d, "rev-parse", "HEAD").stdout if (d / ".git").exists() else "")


@pytest.mark.parametrize("decision", ["allow_now", "allow_once", "deny_now"])
def test_a_decision_for_this_run_writes_no_config(asker, decision):
    """A once-grant is spent by its first use, so a trace of it in the config would hand the
    next run what nobody allowed it."""
    client, d, rescans = asker
    access_request(d, "secret:NTFY_URL")
    run = mk_run(d, "20260105-080000", "running")
    config, head = (d / "routine.yaml").read_bytes(), _head(d)
    answer = _decide(client, decision)
    assert answer.status_code == 200, answer.text
    assert (d / "routine.yaml").read_bytes() == config
    assert _head(d) == head
    assert rescans == []
    assert not (run / "control.json").exists()
    filed = read_json(d / "inbox" / "answer-q-1.json")
    assert filed["decision"] == decision
    assert "account" not in filed


@pytest.mark.parametrize(("decision", "row"), [("allow_forever", True), ("deny_forever", False)])
def test_a_forever_decision_is_in_the_config_before_the_run_reads_the_answer(asker, decision, row):
    """The person's click is the one writer: the engine only applies the same choice to the run
    that asked, so a decision missing from the file would be asked again by the next one."""
    client, d, rescans = asker
    access_request(d, "secret:NTFY_URL")
    run = mk_run(d, "20260105-080000", "running")
    head = _head(d)
    answer = _decide(client, decision)
    assert answer.status_code == 200, answer.text
    assert yaml.safe_load((d / "routine.yaml").read_text())["grants"] == {"secret:NTFY_URL": row}
    assert rescans == [1]
    if head:
        assert _head(d) != head
        assert libgit.git(d, "show", "--name-only", "--format=", "HEAD").stdout.split() == [
            "routine.yaml"]
    change = read_json(run / "control.json")["config_change"]
    assert change["fields"] == ["grants"]
    assert change["values"] == {"grants": {"secret:NTFY_URL": row}}
    assert read_json(d / "inbox" / "answer-q-1.json")["decision"] == decision


def test_a_root_check_set_from_now_on_reaches_the_run_that_is_live(asker):
    """The run that asked may have ended: whichever is live adopts the mode like any edit of it."""
    client, d, _rescans = asker
    pending_question(d, "q-root", type=rootmodes.QTYPE, question="Run it?")
    run = mk_run(d, "20260105-080000", "running")
    answer = client.post("/api/questions/q-root/answer",
                         json={"text": rootmodes.option("any", "general")})
    assert answer.status_code == 200, answer.text
    assert yaml.safe_load((d / "routine.yaml").read_text())["root_check"] == "any"
    change = read_json(run / "control.json")["config_change"]
    assert (change["fields"], change["values"]) == (["root_check"], {"root_check": "any"})


@pytest.mark.parametrize("asker", ["routine"], indirect=True)
def test_once_is_offered_for_exactly_the_uses_the_engine_can_spend(asker):
    """A binding or a level is not a use: granted once, nothing would ever revoke it."""
    client, d, _rescans = asker
    assert set(ONCE) == set(entities.ONCE_CLASSES)
    refused = {"connection:google", "machine:nas", "reminders:local", "recreate:discord"}
    for n, entity in enumerate([*ONCE.values(), *sorted(refused)]):
        access_request(d, entity, qid=f"q-{n}")
        got = _decide(client, "allow_once", qid=f"q-{n}")
        assert got.status_code == (400 if entity in refused else 200), (entity, got.text)
        assert (d / "inbox" / f"answer-q-{n}.json").exists() is (entity not in refused)


@pytest.mark.parametrize("asker", ["routine"], indirect=True)
def test_one_entity_that_cannot_be_granted_once_refuses_the_whole_request(asker):
    client, d, _rescans = asker
    access_request(d, "util:discord", "connection:google")
    got = _decide(client, "allow_once")
    assert got.status_code == 400
    assert "connection:google" in got.json()["detail"]
    assert not (d / "inbox" / "answer-q-1.json").exists()
