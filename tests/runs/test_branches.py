"""Conversation branching (F325): fork at a turn, and hand a branch's result back."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

from rsched.core.paths import atomic_write_json
from rsched.messages import channels, inbox
from rsched.runs import branches
from rsched.runs import conversations as conv_mod
from servers import authed_client, seeded_server

# A tiny but REAL transcript: header, two complete turns, a finish. Turn 1 is the fork point
# used throughout — everything after it belongs to the parent alone.
EVENTS = [
    {"type": "header", "run_id": "c-p:20260827-100000", "routine": "c-p",
     "workflow": {"slug": "converse", "commit": "abc", "version": 3}, "depth": 0},
    {"type": "assistant_action", "turn": 1, "usage": {"in": 900, "out": 40},
     "payload": {"kind": "read_file", "say": "orienting", "path": "state/plan.md"}},
    {"type": "observation", "turn": 1, "payload": {"kind": "read_file", "content": "PLAN"}},
    {"type": "assistant_action", "turn": 2, "usage": {"in": 1200, "out": 60},
     "payload": {"kind": "write_file", "say": "AFTER-THE-FORK", "path": "state/late.md"}},
    {"type": "observation", "turn": 2, "payload": {"kind": "write_file", "ok": True}},
    {"type": "finish", "turn": 2, "payload": {"status": "ok", "summary": "parent went on"}},
]


@pytest.fixture
def server(tmp_path):
    return seeded_server(tmp_path)


def _parent(server, *, slug="c-p"):
    """A conversation with one finished run whose transcript is EVENTS, plus the on-disk
    furniture a fork must carry across."""
    d = conv_mod.create_conversation(server, slug=slug, first_message="do the thing")
    run_dir = d / "runs" / "20260827-100000"
    run_dir.mkdir(parents=True)
    (run_dir / "transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in EVENTS), encoding="utf-8")
    atomic_write_json(run_dir / "status.json", {"state": "finished", "turn": 2})
    (d / "state" / "plan.md").write_text("PLAN", encoding="utf-8")
    (d / "attachments" / "shot.png").write_bytes(b"PNG")
    (d / "artifacts" / "parents-own.md").write_text("the parent's deliverable", encoding="utf-8")
    return d


def test_fork_copies_history_to_the_fork_point_and_no_further(server):
    d = _parent(server)
    made = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)
    bdir = server.conversations_home / made["slug"]
    evs = [json.loads(x) for x in
           (next((bdir / "runs").iterdir()) / "transcript.jsonl").read_text().splitlines()]
    # header + turn 1's action and its observation. The cut snaps to a whole turn: an
    # assistant action without the result it saw would replay as a dangling turn.
    assert [e["type"] for e in evs] == ["header", "assistant_action", "observation"]
    assert not any("AFTER-THE-FORK" in json.dumps(e) for e in evs)
    # the header names the BRANCH — a copied one would have its transcript claiming to be the
    # parent's run, which every read model keys off
    assert evs[0]["routine"] == made["slug"]
    assert evs[0]["run_id"].startswith(made["slug"] + ":")
    assert evs[0]["branched_from"] == {"slug": "c-p", "turn": 1}


def test_fork_strips_usage_so_spend_is_not_counted_twice(server):
    """The parent already accounted for the inherited history's spend; the branch's meters
    must report what the BRANCH cost."""
    d = _parent(server)
    made = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)
    bdir = server.conversations_home / made["slug"]
    evs = [json.loads(x) for x in
           (next((bdir / "runs").iterdir()) / "transcript.jsonl").read_text().splitlines()]
    assert all("usage" not in e for e in evs)
    # ...but the content of what was said is untouched
    assert evs[1]["payload"]["say"] == "orienting"


def test_fork_inherits_config_and_records_its_parent(server):
    d = _parent(server)
    raw_parent = yaml.safe_load((d / "routine.yaml").read_text())
    made = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)
    raw = yaml.safe_load((server.conversations_home / made["slug"] / "routine.yaml").read_text())
    assert raw["parent"]["slug"] == "c-p" and raw["parent"]["turn"] == 1
    for key in ("kind", "models", "permissions", "rules", "budgets", "capabilities",
                "fs_read_roots", "fs_write_roots"):
        if key in raw_parent:
            assert raw[key] == raw_parent[key], f"{key} did not carry over"
    assert raw["name"] != raw_parent["name"]        # it is a branch, and says so


def test_fork_gets_its_own_slug_not_the_parents(server):
    """The branch must load under its OWN slug (its dir name), never the parent's. The parent's
    routine.yaml we copy carries the parent slug; if the fork keeps it, load_routine reads that
    slug (raw["slug"] wins over the dir name) and the branch runs under the PARENT's slug — a
    collision in the runner's slug-keyed active map that wedges both conversations (the parent
    unreachable; a message to the branch refused as an overrun)."""
    from rsched.config import load_routine

    d = _parent(server)
    made = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)
    raw = yaml.safe_load((server.conversations_home / made["slug"] / "routine.yaml").read_text())
    assert raw["slug"] == made["slug"] != "c-p"          # its own dir slug, not the parent's
    cfg, problems = load_routine(server.conversations_home / made["slug"])
    assert cfg.slug == made["slug"]                       # loads under its own slug
    assert not any("does not match directory name" in p for p in problems)


def test_fork_carries_the_files_its_history_refers_to_but_not_artifacts(server):
    """A transcript mentioning attachments/shot.png with no such file is a broken history.
    artifacts/ is the exception: the branch produces its OWN and hands those back — copying
    the parent's would make every hand-back return the parent its own files."""
    d = _parent(server)
    b = server.conversations_home / branches.fork_conversation(
        server, parent_dir=d, parent_slug="c-p", at_turn=1)["slug"]
    assert (b / "state" / "plan.md").read_text() == "PLAN"
    assert (b / "attachments" / "shot.png").read_bytes() == b"PNG"
    assert (b / "main.md").is_file() and (b / "instruction.md").is_file()
    assert (b / "artifacts").is_dir() and not any((b / "artifacts").iterdir())


def test_branch_cannot_mutate_the_original(server):
    """The reason a fork COPIES. Writing all over the branch leaves the parent byte-identical."""
    d = _parent(server)
    before = {p.relative_to(d): p.read_bytes()
              for p in d.rglob("*") if p.is_file()}
    b = server.conversations_home / branches.fork_conversation(
        server, parent_dir=d, parent_slug="c-p", at_turn=1)["slug"]
    (b / "state" / "plan.md").write_text("REWRITTEN BY THE BRANCH", encoding="utf-8")
    (b / "runs" / next((b / "runs").iterdir()).name / "transcript.jsonl").write_text(
        "{}\n", encoding="utf-8")
    (b / "attachments" / "shot.png").write_bytes(b"CLOBBERED")
    after = {p.relative_to(d): p.read_bytes() for p in d.rglob("*") if p.is_file()}
    assert after == before


def test_fork_is_resumable_as_an_ordinary_terminal_run(server):
    """A branch must be a CONTINUED conversation from turn one, not a special case in the
    engine: its first message goes down the ordinary resume_terminal path, which needs a
    terminal status.json beside the copied transcript."""
    from rsched.runs import registry

    d = _parent(server)
    b = server.conversations_home / branches.fork_conversation(
        server, parent_dir=d, parent_slug="c-p", at_turn=1)["slug"]
    runs = registry.run_index(b, b.name)
    assert len(runs) == 1
    assert runs[0].state in registry.TERMINAL_STATES
    assert runs[0].turn == 1


def test_fork_rejects_a_turn_that_is_not_there(server):
    d = _parent(server)
    with pytest.raises(ValueError, match="turn 9"):
        branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=9)


def test_second_branch_gets_its_own_slug(server):
    d = _parent(server)
    a = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)["slug"]
    c = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)["slug"]
    assert a != c and a.startswith("c-p-b") and c.startswith("c-p-b")


# ---- the hand-back -------------------------------------------------------------------------

def test_a_fork_never_writes_into_a_branch_another_fork_just_claimed(server, monkeypatch):
    """The route runs on the threadpool, so a double-submitted fork is two forks at once. A
    free name used to be PICKED (an exists() check) and then created with exist_ok, so the
    fork that lost the race wrote its routine.yaml and transcript over the winner's. Here the
    winner creates b1 a moment before this fork's own mkdir of it."""
    _parent(server)
    home = server.conversations_home
    real_mkdir = Path.mkdir
    raced: list[bool] = []

    def racing_mkdir(self, *args, **kwargs):
        if self == home / "c-p-b1" and not raced:
            raced.append(True)
            real_mkdir(self)                               # the other fork claims b1 first
            (self / "routine.yaml").write_text("slug: c-p-b1\n", encoding="utf-8")
        return real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", racing_mkdir)
    made = branches.fork_conversation(server, parent_dir=home / "c-p", parent_slug="c-p",
                                      at_turn=1)
    monkeypatch.undo()
    assert made["slug"] != "c-p-b1"
    assert (home / "c-p-b1" / "routine.yaml").read_text(encoding="utf-8") == "slug: c-p-b1\n"


def test_handback_delivers_summary_and_artifacts_without_merging(server):
    """Merging is deliberately a HAND-BACK: the parent gets a message and files, and its own
    transcript is untouched — two divergent histories are never interleaved."""
    d = _parent(server)
    slug = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)["slug"]
    b = server.conversations_home / slug
    (b / "artifacts" / "result.md").write_text("what the branch found", encoding="utf-8")

    out = branches.hand_back(server, branch_dir=b, slug=slug, summary="the branch concluded X")
    assert out["parent"] == "c-p" and out["copied"] == 1
    landed = d / "artifacts" / f"from-branch-{slug}" / "result.md"
    assert landed.read_text() == "what the branch found"
    assert (d / "artifacts" / "parents-own.md").is_file()      # never clobbers the parent's own

    msgs = list((d / "inbox").glob("msg-branch-*.json"))
    assert len(msgs) == 1
    record = json.loads(msgs[0].read_text())
    text = record["text"]
    assert "the branch concluded X" in text and slug in text
    assert "not a merge" in text
    # the hand-back NAMES what it left, the way a subtask's does — not a bare count the
    # parent would have to go and list a directory to interpret
    assert f"artifacts/from-branch-{slug}/result.md" in text
    # the parent's transcript is untouched — the hand-back is a delivery, not a rewrite
    tp = d / "runs" / "20260827-100000" / "transcript.jsonl"
    assert [json.loads(x)["type"] for x in tp.read_text().splitlines()] == [
        e["type"] for e in EVENTS]


def test_handback_is_idempotent_and_survives_a_second_pass(server):
    d = _parent(server)
    slug = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)["slug"]
    b = server.conversations_home / slug
    (b / "artifacts" / "result.md").write_text("v1", encoding="utf-8")
    branches.hand_back(server, branch_dir=b, slug=slug, summary="first pass")
    (b / "artifacts" / "result.md").write_text("v2", encoding="utf-8")
    branches.hand_back(server, branch_dir=b, slug=slug, summary="second pass")
    assert (d / "artifacts" / f"from-branch-{slug}" / "result.md").read_text() == "v2"


def test_handback_is_delivered_on_the_branch_channel_not_the_user_one(server):
    """`via` is the delivery-policy switch, not a label. A hand-back filed as "conversation"
    is a USER via: the composer offers it as the operator's own editable queued message, the
    reap sweeps it as a stranded user message and RESUMES the parent — the wake this module's
    own contract says never happens — and the run counts a machine delivery as the user having
    spoken (the create_routine confirm gate and the `user-spoke` assist both read that count).
    """
    d = _parent(server)
    slug = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)["slug"]
    branches.hand_back(server, branch_dir=server.conversations_home / slug, slug=slug,
                       summary="done")
    record = json.loads(next((d / "inbox").glob("msg-branch-*.json")).read_text())
    assert record["via"] == "branch"
    assert record["via"] in channels.LIVE_MESSAGE_VIAS      # the parent's next reply drains it
    assert record["via"] not in channels.USER_MESSAGE_VIAS  # …but nothing wakes the parent for it
    assert not channels.user_authored(record["via"])
    assert not inbox.has_pending_messages(d, vias=channels.USER_MESSAGE_VIAS)


def test_handback_refuses_from_a_root_conversation(server):
    d = _parent(server)
    with pytest.raises(ValueError, match="not a branch"):
        branches.hand_back(server, branch_dir=d, slug="c-p", summary="x")


def test_handback_refuses_when_the_parent_is_gone(server):
    d = _parent(server)
    slug = branches.fork_conversation(server, parent_dir=d, parent_slug="c-p", at_turn=1)["slug"]
    shutil.rmtree(d)
    with pytest.raises(ValueError, match="no longer exists"):
        branches.hand_back(server, branch_dir=server.conversations_home / slug, slug=slug,
                           summary="x")


# ---- the API -------------------------------------------------------------------------------

@pytest.fixture
def client(server):
    with authed_client(server) as c:
        yield c


def test_api_fork_handback_and_lineage(server, client):
    d = _parent(server)
    r = client.post("/api/conversations/c-p/branch", json={"turn": 1, "name": "Other path"})
    assert r.status_code == 200
    slug = r.json()["slug"]

    lin = client.get(f"/api/conversations/{slug}/lineage").json()
    assert lin["parent"]["slug"] == "c-p" and lin["parent"]["exists"] is True
    assert lin["parent"]["turn"] == 1
    # ...and the parent sees the branch, so a page can offer the way down as well as back
    back = client.get("/api/conversations/c-p/lineage").json()
    assert [b["slug"] for b in back["branches"]] == [slug]
    assert back["branches"][0]["name"] == "Other path"
    assert back["parent"] is None

    assert client.post(f"/api/conversations/{slug}/handback",
                       json={"summary": ""}).status_code == 400    # a summary IS the hand-back
    ok = client.post(f"/api/conversations/{slug}/handback", json={"summary": "done"})
    assert ok.status_code == 200 and ok.json()["parent"] == "c-p"
    assert list((d / "inbox").glob("msg-branch-*.json"))


def test_api_fork_refuses_mid_reply(server, client):
    """The fork point must be a settled turn — mid-reply the transcript is still growing."""
    d = _parent(server)
    atomic_write_json(d / "runs" / "20260827-100000" / "status.json",
                      {"state": "running", "turn": 2})
    r = client.post("/api/conversations/c-p/branch", json={"turn": 1})
    assert r.status_code == 409 and "mid-reply" in r.json()["detail"]


def test_api_lineage_reports_a_deleted_parent_instead_of_hiding_it(server, client):
    d = _parent(server)
    slug = client.post("/api/conversations/c-p/branch", json={"turn": 1}).json()["slug"]
    shutil.rmtree(d)
    lin = client.get(f"/api/conversations/{slug}/lineage").json()
    assert lin["parent"]["slug"] == "c-p" and lin["parent"]["exists"] is False


def test_api_lineage_survives_another_conversations_broken_config(server, client):
    """Lineage reads every conversation's routine.yaml to find the branches, and `read_yaml`
    RAISES on a file that does not parse (on purpose — it guards read-modify-writes). One
    hand-broken conversation made every conversation's lineage a 500; the catalog, by
    contrast, lists such a file as an unloadable conversation and carries on."""
    _parent(server)
    slug = client.post("/api/conversations/c-p/branch", json={"turn": 1}).json()["slug"]
    broken = server.conversations_home / "c-broken"
    broken.mkdir()
    (broken / "routine.yaml").write_text("name: [unclosed\n", encoding="utf-8")
    (server.conversations_home / "c-list").mkdir()
    (server.conversations_home / "c-list" / "routine.yaml").write_text("- a\n- b\n",
                                                                      encoding="utf-8")
    back = client.get("/api/conversations/c-p/lineage")
    assert back.status_code == 200, back.text
    assert [b["slug"] for b in back.json()["branches"]] == [slug]


def test_api_lineage_does_not_call_a_parent_with_a_broken_config_deleted(server, client):
    """`exists` is about the conversation, not about whether its file parses: the list still
    shows it, so the branch's way back must still lead there."""
    d = _parent(server)
    slug = client.post("/api/conversations/c-p/branch", json={"turn": 1}).json()["slug"]
    (d / "routine.yaml").write_text("name: [unclosed\n", encoding="utf-8")
    parent = client.get(f"/api/conversations/{slug}/lineage").json()["parent"]
    assert (parent["slug"], parent["name"], parent["exists"]) == ("c-p", "c-p", True)


def test_api_fork_copies_off_the_event_loop(server, client, monkeypatch):
    """A fork copies every attachment of the parent: on the event loop that froze every other
    request and live tail for as long as the copy took."""
    import asyncio

    _parent(server)
    real, on_loop = branches.fork_conversation, []

    def spy(*args, **kwargs):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return real(*args, **kwargs)

    monkeypatch.setattr(branches, "fork_conversation", spy)
    assert client.post("/api/conversations/c-p/branch", json={"turn": 1}).status_code == 200
    assert on_loop == [False]
