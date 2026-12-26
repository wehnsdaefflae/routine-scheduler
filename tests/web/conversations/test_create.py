"""Starting a conversation: what the create form scaffolds, and every choice that has to be made
before the first reply, which fires on create."""

from __future__ import annotations

import json

import pytest
import yaml

from decision_builders import quiet_runner_client, tiny_window_model
from rsched.config import load_routine
from rsched.core.paths import atomic_write_json
from rsched.runs import conversations as conv_mod
from servers import LIBRARY_SEED, seeded_server


@pytest.fixture
def server(tmp_path):
    """Tmp homes over a copy of the real library seed."""
    return seeded_server(tmp_path)


@pytest.fixture
def client(server):
    with quiet_runner_client(server) as c:
        yield c, server


def test_converse_seed_lints_clean():
    from rsched.library import docs
    from rsched.lint.documents import lint_rule_text
    from rsched.lint.workflows import lint_workflow_py

    rules = docs.slugs(LIBRARY_SEED / "rules")
    assert "git-checkpoint" in rules
    src = (LIBRARY_SEED / "workflows" / "converse.py").read_text()
    assert lint_workflow_py(src, filename="converse.py", rule_slugs=rules) == []
    raw = (LIBRARY_SEED / "rules" / "git-checkpoint.md").read_text()
    assert lint_rule_text(raw, filename="git-checkpoint.md") == []


def test_the_scaffold_on_disk(server):
    d = conv_mod.create_conversation(server, slug="c-test", first_message="Fix the flaky test\nin repo X",
                                     workdir=str(server.routines_home))
    assert not (d / ".git").exists()            # unversioned by design — delete means gone
    cfg, problems = load_routine(d)
    assert cfg is not None and not problems
    # no reply ceiling by default — the goals bound a reply, not a counter (conversations.py)
    assert cfg.cron == "" and cfg.budgets["max_turns"] == -1
    assert cfg.budgets["max_wall_clock_min"] == -1 and cfg.budgets["max_total_tokens"] == -1
    tuning = yaml.safe_load((d / "tuning.yaml").read_text())
    assert tuning["deliberation"] == "standard"      # the routine default, not `deliberate`
    assert cfg.fs_write_roots and cfg.fs_read_roots
    raw = yaml.safe_load((d / "routine.yaml").read_text())
    assert raw["kind"] == "conversation"
    main = (d / "main.md").read_text()
    assert "materialized_from" in main and "converse" in main
    assert "## Standing practices" not in main     # the prompt names held rules at boot
    assert "git-checkpoint" in raw["rules"]
    assert not (d / "rules").exists()          # the prose lives in the library, nowhere else
    assert (d / "instruction.md").read_text().startswith("Fix the flaky test")
    assert (d / "artifacts").is_dir() and (d / "attachments").is_dir()
    assert cfg.name == conv_mod.fallback_title("Fix the flaky test")


def test_attachment_note_and_fallback_title():
    assert conv_mod.attachment_note([]) == ""
    note = conv_mod.attachment_note(["attachments/a.png", "attachments/b.csv"])
    assert "attachments/a.png" in note and "view_image" in note
    # the block is prose the model reads: it names the capability, never the util the engine
    # falls back to for a non-multimodal model
    assert "vision" not in note
    assert conv_mod.fallback_title("  \n\nHello   world\nmore") == "Hello world"
    assert len(conv_mod.fallback_title("x" * 200)) <= 61


def test_create_list_detail_message_delete(client):
    c, server = client
    r = c.post("/api/conversations", data={"text": "Summarize the repo"},
               files=[("files", ("notes.txt", b"hello", "text/plain"))])
    assert r.status_code == 200, r.text
    slug = r.json()["slug"]
    assert ("fire", slug) in c.app.state.runner.calls
    conv_dir = server.conversations_home / slug
    saved = list((conv_dir / "attachments").iterdir())
    assert len(saved) == 1 and saved[0].name.endswith("-notes.txt")
    instruction = (conv_dir / "instruction.md").read_text()
    assert "Summarize the repo" in instruction and "attachments/" in instruction

    items = c.get("/api/conversations").json()
    assert [i["slug"] for i in items] == [slug]
    assert items[0]["state"] == "running"

    detail = c.get(f"/api/conversations/{slug}").json()
    assert detail["title"] and detail["budgets"]["max_turns"] == -1
    perm = {p["slug"]: p for p in detail["permissions"]}
    assert perm["shell"]["active"] is False                  # off by default, one-click grant
    assert perm["scheduling"]["routine_only"] is True        # greyed in the panel
    assert "git-checkpoint" in detail["rules"]

    # message to the LIVE run → inbox only (mid-run injection)
    r = c.post(f"/api/conversations/{slug}/message", data={"text": "also check the README"})
    assert r.json()["delivery"] == "mid-run"
    msgs = list((conv_dir / "inbox").glob("msg-*.json"))
    assert len(msgs) == 1

    # message to a FINISHED run → resume in place
    ts = detail["run_id"].split(":")[1]
    atomic_write_json(conv_dir / "runs" / ts / "status.json",
                      {"run_id": detail["run_id"], "state": "finished", "turn": 3})
    r = c.post(f"/api/conversations/{slug}/message", data={"text": "continue"},
               files=[("files", ("data.csv", b"a,b\n1,2", "text/csv"))])
    assert r.json()["delivery"] == "resumed"
    assert ("resume", slug) in c.app.state.runner.calls
    newest = max((conv_dir / "inbox").glob("msg-*.json"),
                 key=lambda f: f.stat().st_mtime_ns)   # names carry a uuid — mtime orders
    assert "data.csv" in newest.read_text()

    # home-aware run resolution: the conversation's run answers on /api/runs
    (conv_dir / "runs" / ts / "transcript.jsonl").write_text("")
    assert c.get(f"/api/runs/{slug}:{ts}").status_code == 200
    assert c.get(f"/api/runs/{slug}:{ts}/transcript").status_code == 200

    r = c.delete(f"/api/conversations/{slug}")
    assert r.status_code == 200 and not conv_dir.exists()


def test_budgets_ride_the_create_form(client):
    c, server = client
    r = c.post("/api/conversations",
               data={"text": "bounded task", "max_turns": "5", "max_total_turns": "40"})
    assert r.status_code == 200, r.text
    slug = r.json()["slug"]
    raw = yaml.safe_load((server.conversations_home / slug / "routine.yaml").read_text())
    assert raw["budgets"]["max_turns"] == 5            # per-reply cap
    assert raw["budgets"]["max_total_turns"] == 40     # whole-conversation cap
    # blank fields keep the conversation defaults; a non-numeric budget is a 400
    slug2 = c.post("/api/conversations", data={"text": "plain"}).json()["slug"]
    raw2 = yaml.safe_load((server.conversations_home / slug2 / "routine.yaml").read_text())
    assert raw2["budgets"]["max_turns"] == -1 and raw2["budgets"]["max_total_turns"] == -1
    assert c.post("/api/conversations", data={"text": "x", "max_turns": "lots"}).status_code == 400


def test_the_defaults_a_new_conversation_gets_are_served_before_create(client):
    """The composer offers the layers a new conversation gets BEFORE it exists, because the first
    reply fires on create and would miss a later toggle."""
    c, _server = client
    d = c.get("/api/conversations/defaults").json()
    perm = {p["slug"]: p for p in d["permissions"]}
    assert perm["util-authoring"]["active"] is True          # a conversation default
    assert perm["shell"]["active"] is False                  # off by default, one-click grant
    assert perm["scheduling"]["routine_only"] is True        # greyed in the composer too
    assert d["budgets"]["max_turns"] == -1
    assert d["deliberation"] == "standard"
    assert "actions" in d["capabilities"]["active"]
    # the library's rules (slug + summary, for the picker)
    # and the set a new conversation holds by default.
    assert d["library_rules"] and all(set(r) == {"slug", "summary"} for r in d["library_rules"])
    assert set(d["rules"]) <= {r["slug"] for r in d["library_rules"]}


def test_rules_ride_the_create_form(client):
    """A rule reaches the prompt through main.md's standing-practices tail, written at create:
    one bound afterwards never governs the first reply."""
    import json

    import yaml

    c, server = client
    defaults = c.get("/api/conversations/defaults").json()
    pick = [defaults["library_rules"][0]["slug"]]
    slug = c.post("/api/conversations", data={
        "text": "ruled task", "rules": json.dumps(pick)}).json()["slug"]
    raw = yaml.safe_load(
        (server.conversations_home / slug / "routine.yaml").read_text(encoding="utf-8"))
    assert raw["rules"] == pick
    # …and the chosen rule is actually woven into the recipe the first reply reads
    main = (server.conversations_home / slug / "main.md").read_text(encoding="utf-8")
    assert pick[0] in main


def test_an_unknown_rule_is_refused_at_create(client):
    """A typo must not leave a tail naming a practice nobody wrote."""
    import json

    c, _server = client
    r = c.post("/api/conversations", data={
        "text": "x", "rules": json.dumps(["no-such-rule"])})
    assert r.status_code == 400 and "no such rule" in r.json()["detail"]


def test_an_unconnected_account_is_refused_at_create(client):
    """A binding to an account that is not connected fails at its first use, so it is refused at
    the click."""
    import json

    c, _server = client
    r = c.post("/api/conversations", data={
        "text": "x", "connections": json.dumps({"google": "nobody"})})
    assert r.status_code == 400 and "no connected account" in r.json()["detail"]
    r2 = c.post("/api/conversations", data={
        "text": "x", "connections": json.dumps({"frobnitz": "a"})})
    assert r2.status_code == 400 and "unknown provider" in r2.json()["detail"]


def test_permission_layers_and_ceilings_ride_the_create_form(client):
    """The form goes through the same resolve, cascade and floor as the header's save, and all of
    it governs the first reply."""
    import json

    c, server = client
    defaults = c.get("/api/conversations/defaults").json()
    active = [p["slug"] for p in defaults["permissions"]
              if p["active"] and not p.get("routine_only")] + ["shell"]
    r = c.post("/api/conversations", data={
        "text": "shelly task", "deliberation": "terse",
        "max_wall_clock_min": "45", "max_total_tokens": "123000",
        "permissions": json.dumps({"active": active}),
    })
    assert r.status_code == 200, r.text
    conv_dir = server.conversations_home / r.json()["slug"]
    raw = yaml.safe_load((conv_dir / "routine.yaml").read_text())
    assert "shell" in raw["permissions"]
    assert "shell" in raw["capabilities"]["actions"]         # the requires cascade raised it
    assert raw["budgets"]["max_wall_clock_min"] == 45
    assert raw["budgets"]["max_total_tokens"] == 123000
    tuning = yaml.safe_load((conv_dir / "tuning.yaml").read_text())
    assert tuning["deliberation"] == "terse"
    # junk is rejected up front, before anything lands on disk
    assert c.post("/api/conversations",
                  data={"text": "x", "deliberation": "extreme"}).status_code == 400
    assert c.post("/api/conversations",
                  data={"text": "x", "permissions": "{not json"}).status_code == 400


def test_folder_access_rides_the_create_form(client):
    """The workdir comes first, write roots are readable too, and nothing is listed twice: the
    same keys an allow-forever folder grant is written to."""
    import json

    c, server = client
    r = c.post("/api/conversations", data={
        "text": "work on my data", "workdir": "~/projects/x",
        "fs_write_roots": json.dumps(["/srv/videos", "~/projects/x", "/srv/videos/"]),
        "fs_read_roots": json.dumps(["~/datasets", "/srv/videos"]),
    })
    assert r.status_code == 200, r.text
    slug = r.json()["slug"]
    raw = yaml.safe_load((server.conversations_home / slug / "routine.yaml").read_text())
    assert raw["fs_write_roots"] == ["~/projects/x", "/srv/videos"]
    assert raw["fs_read_roots"] == ["~/projects/x", "/srv/videos", "~/datasets"]
    # the detail payload exposes the full lists (workdir stays write_roots[0])
    d = c.get(f"/api/conversations/{slug}").json()
    assert d["workdir"].endswith("projects/x")
    assert d["fs_write_roots"] == ["~/projects/x", "/srv/videos"]
    assert d["fs_read_roots"] == ["~/projects/x", "/srv/videos", "~/datasets"]
    # relative paths and non-JSON payloads are refused before anything lands on disk
    assert c.post("/api/conversations", data={
        "text": "x", "fs_write_roots": json.dumps(["srv/videos"])}).status_code == 400
    assert c.post("/api/conversations", data={
        "text": "x", "fs_read_roots": "not json"}).status_code == 400


def test_create_refuses_model_the_harness_cannot_run(client):
    """A model whose window minus its output reservation leaves no input budget dies on its first
    completion, so the refusal names the numbers and the fix."""
    c, server = client
    tiny_window_model(server)
    r = c.post("/api/conversations", data={"text": "t", "model": "tiny"})
    assert r.status_code == 400
    assert "cannot run a single turn" in r.json()["detail"]
    assert "16,384" in r.json()["detail"]
    # a workable model still passes (the fixture's default: 100k chars, default output cap)
    assert c.post("/api/conversations", data={"text": "t", "model": "m"}).status_code == 200


def test_every_model_role_can_be_chosen_at_create(client):
    """The uncensored role a refused request is handed to must be settable before the first
    reply; the single `model` field seeds only main and tool_call."""
    c, server = client
    from rsched.config import ModelConfig
    server.models["hp"] = ModelConfig(name="hp", endpoint="dummy", model="h",
                                      context_tokens=200_000, max_tokens=4_096)
    r = c.post("/api/conversations", data={
        "text": "t",
        "models": json.dumps({"main": "m", "tool_call": "m", "uncensored": "hp"}),
    })
    assert r.status_code == 200
    slug = r.json()["slug"]
    raw = yaml.safe_load((server.conversations_home / slug / "routine.yaml").read_text())
    assert raw["models"] == {"main": "m", "tool_call": "m", "uncensored": "hp"}
    # the detail endpoint round-trips all three roles
    got = c.get(f"/api/conversations/{slug}").json()["models"]
    assert got["uncensored"] == "hp" and got["main"] == "m"


def test_a_bad_role_model_is_refused_at_create(client):
    """An unknown role, a name outside the catalog and an unrunnable window are each refused, as
    the PATCH refuses them."""
    c, server = client
    tiny_window_model(server)
    assert c.post("/api/conversations", data={
        "text": "t", "models": json.dumps({"bogus_role": "m"})}).status_code == 400
    assert c.post("/api/conversations", data={
        "text": "t", "models": json.dumps({"uncensored": "nope"})}).status_code == 400
    assert c.post("/api/conversations", data={
        "text": "t", "models": json.dumps({"uncensored": "tiny"})}).status_code == 400
    assert c.post("/api/conversations", data={
        "text": "t", "models": "not-json"}).status_code == 400


def test_creation_floors_capabilities_like_save(server):
    """A held doc whose `requires` names an ungated action cannot smuggle it into the config,
    while the util it reserves survives."""
    (server.permissions_home / "leaky.md").write_text(
        "---\nrequires:\n  actions: [finish]\n  utils: [remote]\n---\n"
        "# permission: leaky\n\nA doc whose requires lists the ungated `finish` kind.\n",
        encoding="utf-8")
    d = conv_mod.create_conversation(server, slug="c-floor", first_message="hi",
                                     permissions=["leaky"])
    cfg, problems = load_routine(d)
    assert not problems and cfg is not None
    assert cfg.permissions == ["leaky"]
    assert cfg.capabilities["utils"] == ["remote"]      # required by the held doc - kept
    assert cfg.capabilities["actions"] == []            # finish is not a gated kind - floored
