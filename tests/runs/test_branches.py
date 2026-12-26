"""A conversation branch: what a fork copies, what stays the parent's, and how the branch's result
returns as a hand-back that never merges the two histories."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest
import yaml

from conversation_events import PARENT_EVENTS, PARENT_TS, finished_conversation
from rsched.config import load_routine
from rsched.core.paths import atomic_write_json
from rsched.engine.children import build
from rsched.messages import channels, inbox
from rsched.runs import branches, registry
from rsched.runs.transcript import read_events
from servers import authed_client, seeded_server


@pytest.fixture
def server(tmp_path):
    return seeded_server(tmp_path)


@pytest.fixture
def parent(server):
    return finished_conversation(server)


def _fork(server, parent_dir: Path, *, at_turn: int = 1) -> Path:
    """A fork's directory, whose name is its slug."""
    return branches.fork_conversation(server, parent_dir=parent_dir, parent_slug=parent_dir.name,
                                      at_turn=at_turn)["dir"]


def _config(conversation: Path) -> dict:
    return yaml.safe_load((conversation / "routine.yaml").read_text(encoding="utf-8"))


def _history(branch: Path) -> list[dict]:
    (run_dir,) = (branch / "runs").iterdir()
    return read_events(run_dir / "transcript.jsonl")[0]


def _files(conversation: Path) -> dict[Path, bytes]:
    return {p.relative_to(conversation): p.read_bytes()
            for p in conversation.rglob("*") if p.is_file()}


def test_a_fork_copies_the_history_up_to_the_fork_turn_and_no_further(server, parent):
    """The cut is a whole turn: an action without the result it saw would replay as a dangling
    turn. The header names the branch, because every read model keys off it."""
    branch = _fork(server, parent)
    events = _history(branch)
    assert [e["type"] for e in events] == ["header", "assistant_action", "observation"]
    assert not any("AFTER-THE-FORK" in json.dumps(e) for e in events)
    assert events[0]["routine"] == branch.name
    assert events[0]["run_id"].startswith(branch.name + ":")
    assert events[0]["branched_from"] == {"slug": "c-p", "turn": 1}


def test_an_inherited_turn_keeps_its_words_and_loses_its_usage(server, parent):
    """The parent already accounted for that spend: the branch's meters report what the BRANCH
    cost."""
    events = _history(_fork(server, parent))
    assert all("usage" not in e for e in events)
    assert events[1]["payload"]["say"] == "orienting"


def test_a_fork_inherits_the_config_and_records_its_parent(server, parent):
    raw_parent, raw = _config(parent), _config(_fork(server, parent))
    assert raw["parent"]["slug"] == "c-p" and raw["parent"]["turn"] == 1
    for key in ("kind", "models", "permissions", "rules", "budgets", "capabilities",
                "fs_read_roots", "fs_write_roots"):
        if key in raw_parent:
            assert raw[key] == raw_parent[key], f"{key} did not carry over"
    assert raw["name"] != raw_parent["name"]        # it is a branch, and says so


def test_a_fork_loads_under_its_own_slug(server, parent):
    """The copied config carries the parent's slug, and the slug in the file wins over the
    directory name: kept, both conversations would collide in the runner's slug-keyed map."""
    branch = _fork(server, parent)
    assert _config(branch)["slug"] == branch.name != "c-p"
    cfg, problems = load_routine(branch)
    assert cfg.slug == branch.name
    assert not any("does not match directory name" in p for p in problems)


def test_a_fork_carries_the_files_its_history_names_but_not_the_artifacts(server, parent):
    """A transcript naming attachments/shot.png with no such file is a broken history. The branch
    produces its OWN artifacts: copied ones would return to the parent with every hand-back."""
    branch = _fork(server, parent)
    assert (branch / "state" / "plan.md").read_text(encoding="utf-8") == "PLAN"
    assert (branch / "attachments" / "shot.png").read_bytes() == b"PNG"
    assert (branch / "main.md").is_file() and (branch / "instruction.md").is_file()
    assert (branch / "artifacts").is_dir() and not any((branch / "artifacts").iterdir())


def test_a_branch_cannot_change_the_original(server, parent):
    """The reason a fork COPIES: whatever the branch overwrites, the parent stays
    byte-identical."""
    before = _files(parent)
    branch = _fork(server, parent)
    for name in _files(branch):
        (branch / name).write_bytes(b"CLOBBERED")
    assert _files(parent) == before


def test_a_fork_is_an_ordinary_finished_run(server, parent):
    """Its first message takes the ordinary resume path, which needs a terminal status beside the
    copied transcript, so a branch is no special case in the engine."""
    branch = _fork(server, parent)
    (run,) = registry.run_index(branch, branch.name)
    assert run.state in registry.TERMINAL_STATES
    assert run.turn == 1


def test_a_fork_at_a_turn_that_is_not_there_is_refused(server, parent):
    with pytest.raises(ValueError, match="turn 9"):
        _fork(server, parent, at_turn=9)


def test_a_second_branch_gets_a_name_of_its_own(server, parent):
    first, second = _fork(server, parent).name, _fork(server, parent).name
    assert first != second
    assert first.startswith("c-p-b") and second.startswith("c-p-b")


def test_a_fork_never_writes_into_a_branch_another_fork_just_claimed(server, parent, monkeypatch):
    """The route runs on the threadpool, so a double-submitted fork is two at once: creating the
    directory IS the claim. The other fork takes b1 just before this one's own mkdir of it."""
    first = server.conversations_home / "c-p-b1"
    real_mkdir = Path.mkdir
    raced: list[bool] = []

    def racing_mkdir(self, *args, **kwargs):
        if self == first and not raced:
            raced.append(True)
            real_mkdir(self)
            (self / "routine.yaml").write_text("slug: c-p-b1\n", encoding="utf-8")
        return real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", racing_mkdir)
    made = _fork(server, parent)
    monkeypatch.undo()
    assert raced and made.name != "c-p-b1"
    assert (first / "routine.yaml").read_text(encoding="utf-8") == "slug: c-p-b1\n"


def test_a_branch_of_a_branch_records_every_fork(server, parent):
    """In both places, because different code reads each: the config for the lineage a page
    shows, the transcript's header for the cut a rewind makes."""
    middle = _fork(server, parent)
    last = _fork(server, middle)
    assert _config(middle)["lineage"] == [{"slug": "c-p", "turn": 1}]
    raw = _config(last)
    assert raw["lineage"] == [{"slug": "c-p", "turn": 1}, {"slug": middle.name, "turn": 1}]
    assert raw["parent"]["slug"] == middle.name
    header = _history(last)[0]
    assert header["lineage"] == raw["lineage"]
    assert header["branched_from"] == {"slug": middle.name, "turn": 1}


def test_a_branchs_first_child_run_is_number_one(server, parent):
    """Children are numbered from the directories on disk, and a fork copies no run: whatever
    children the inherited history names, the branch starts its own count."""
    (parent / "runs" / PARENT_TS / "sub" / "3").mkdir(parents=True)
    (run_dir,) = (_fork(server, parent) / "runs").iterdir()
    assert build._highest_child_number(run_dir) == 0
    (run_dir / "sub" / "1").mkdir(parents=True)
    assert build._highest_child_number(run_dir) == 1


# ---- the hand-back -------------------------------------------------------------------------

def _hand_back(server, branch: Path, summary: str = "done") -> dict:
    return branches.hand_back(server, branch_dir=branch, slug=branch.name, summary=summary)


def _delivered(parent: Path) -> dict:
    (message,) = (parent / "inbox").glob("msg-branch-*.json")
    return json.loads(message.read_text(encoding="utf-8"))


def test_a_hand_back_delivers_the_summary_and_names_the_files(server, parent):
    """It is a delivery, not a merge: two divergent histories are never interleaved, so the
    parent's own transcript and files stay as they were."""
    branch = _fork(server, parent)
    (branch / "artifacts" / "result.md").write_text("what the branch found", encoding="utf-8")
    out = _hand_back(server, branch, "the branch concluded X")
    assert out["parent"] == "c-p" and out["copied"] == 1
    landed = f"artifacts/from-branch-{branch.name}/result.md"
    assert (parent / landed).read_text(encoding="utf-8") == "what the branch found"
    assert (parent / "artifacts" / "parents-own.md").is_file()
    text = _delivered(parent)["text"]
    assert "the branch concluded X" in text and branch.name in text and "not a merge" in text
    assert landed in text                 # a bare count would send the parent listing a folder
    assert _history(parent) == PARENT_EVENTS


def test_a_second_hand_back_replaces_the_files_of_the_first(server, parent):
    branch = _fork(server, parent)
    for version in ("v1", "v2"):
        (branch / "artifacts" / "result.md").write_text(version, encoding="utf-8")
        _hand_back(server, branch, version)
    landed = parent / "artifacts" / f"from-branch-{branch.name}" / "result.md"
    assert landed.read_text(encoding="utf-8") == "v2"


def test_a_hand_back_is_a_machines_delivery_not_the_users(server, parent):
    """On a user channel the composer would offer it as the operator's own queued text, the reap
    would resume the parent for it, and the run would count the person as having spoken."""
    _hand_back(server, _fork(server, parent))
    via = _delivered(parent)["via"]
    assert via == "branch" and via in channels.LIVE_MESSAGE_VIAS
    assert not channels.user_authored(via)
    assert not inbox.has_pending_messages(parent, vias=channels.USER_MESSAGE_VIAS)


def test_a_conversation_with_no_parent_has_nothing_to_hand_back_to(server, parent):
    with pytest.raises(ValueError, match="not a branch"):
        _hand_back(server, parent)


def test_a_hand_back_to_a_deleted_parent_is_refused(server, parent):
    branch = _fork(server, parent)
    shutil.rmtree(parent)
    with pytest.raises(ValueError, match="no longer exists"):
        _hand_back(server, branch)


# ---- the routes ----------------------------------------------------------------------------

@pytest.fixture
def client(server, parent):
    with authed_client(server) as c:
        yield c


def test_the_routes_fork_a_conversation_and_hand_its_result_back(client, parent):
    """An empty summary is refused: the summary IS the hand-back."""
    made = client.post("/api/conversations/c-p/branch", json={"turn": 1, "name": "Other path"})
    assert made.status_code == 200, made.text
    url = f"/api/conversations/{made.json()['slug']}/handback"
    assert client.post(url, json={"summary": ""}).status_code == 400
    handed = client.post(url, json={"summary": "done"})
    assert handed.status_code == 200 and handed.json()["parent"] == "c-p"
    assert "done" in _delivered(parent)["text"]


def test_a_fork_mid_reply_is_refused(client, parent):
    """The fork point is a settled turn, and mid-reply the transcript is still growing."""
    atomic_write_json(parent / "runs" / PARENT_TS / "status.json", {"state": "running", "turn": 2})
    r = client.post("/api/conversations/c-p/branch", json={"turn": 1})
    assert r.status_code == 409 and "mid-reply" in r.json()["detail"]


def test_a_fork_copies_off_the_event_loop(client, monkeypatch):
    """It copies every attachment of the parent, and on the event loop that would hold every
    other request and live tail for as long as the copy takes."""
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
