"""The CAPABILITIES section states what this run can ACTUALLY reach — the grant narrowed by the
workflow's kinds, the library as it is, the machines and shares as they came up — and never
teaches a capability the engine would refuse. A part that cannot be read costs its own line."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from prompt_loops import prompt_ctx
from rsched.config.decisions import DecisionEndpointConfig, DecisionModelConfig
from rsched.engine.prompt.capabilities import capabilities_digest
from rsched.engine.prompt.composer import build_system_prompt
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.secrets import store as secret_store

PERMISSIONS = {
    "shell": "actions: [shell]",
    "util-authoring": "actions: [write_util, revise_util]",
    "recipe-authoring": "actions: [write_recipe]",
    "messaging-zulip": "utils: [zulip:send]",
}


def _line(text: str, start: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(start))


def _permission_library(ctx) -> None:
    home = ctx.server.permissions_home
    home.mkdir(parents=True, exist_ok=True)
    for slug, requires in PERMISSIONS.items():
        (home / f"{slug}.md").write_text(
            f"---\ntags: [a, b, c]\nrequires:\n  {requires}\n---\n"
            f"# permission: {slug} — what it is\n\nConduct for {slug}.\n", encoding="utf-8")


# --- the kinds and the permissions ---------------------------------------------------------

def test_the_kinds_line_is_what_the_grants_and_the_tools_list_leave(make_routine, tmp_path):
    """A gated kind is named once it is granted, and a workflow's `tools:` narrows the rest."""
    ctx = prompt_ctx(make_routine, tmp_path)
    ctx.grants = GrantPolicy()
    usable = _line(capabilities_digest(ctx), "Action kinds usable")
    assert "util" in usable and "write_util" not in usable
    ctx.grants = GrantPolicy(actions=frozenset({"write_util"}))
    assert "write_util" in _line(capabilities_digest(ctx), "Action kinds usable")
    narrow = _line(capabilities_digest(ctx, {"ask_user", "read_file", "finish"}),
                   "Action kinds usable")
    assert "ask_user" in narrow and "util" not in narrow and "child" not in narrow


def test_a_granted_kind_the_tools_list_leaves_out_is_not_advertised(make_routine, tmp_path):
    """Every line keys on the same effective kinds: a recipe whose `tools:` omits a kind is never
    told about one its schema refuses."""
    ctx = prompt_ctx(make_routine, tmp_path)
    gated = ("write_util", "remove_util", "write_rule", "shell", "schedule_run")
    ctx.grants = GrantPolicy(actions=frozenset(gated), confirm="never", rule_confirm="never")
    held = _line(capabilities_digest(ctx), "Capabilities enabled")
    for kind in (*gated, "script"):
        assert f"{kind} (" in held or f"{kind} — " in held, kind
    narrow = _line(capabilities_digest(ctx, {"read_file", "write_file", "finish"}),
                   "Capabilities enabled")
    assert "(none beyond the base kinds)" in narrow
    for kind in (*gated, "script"):
        assert kind not in narrow, kind


def test_a_run_is_told_where_its_commands_run_when_that_is_the_machine(make_routine, tmp_path):
    """Its HOME, /tmp and network are other ones there. One that can run no command, or runs them
    beside the engine, has nothing to know."""
    ctx = prompt_ctx(make_routine, tmp_path)
    assert "virtual machine" not in capabilities_digest(ctx)
    ctx.routine.isolation = "vm"
    line = _line(capabilities_digest(ctx), "Your commands")
    assert "virtual machine" in line and "same paths" in line and "HOME and /tmp" in line
    assert "Your commands" not in capabilities_digest(ctx, {"read_file", "write_file", "finish"})


@pytest.mark.parametrize(("kinds", "active", "named"), [
    ({"read_file", "write_file", "edit_file", "list_models", "report", "finish"},
     ("shell", "util-authoring", "recipe-authoring"), ["recipe-authoring"]),
    ({"shell", "util", "write_util", "read_file", "finish"},
     ("shell", "util-authoring"), ["shell", "util-authoring"]),
    ({"read_file", "finish"}, ("messaging-zulip",), []),
    ({"read_file", "util", "finish"}, ("messaging-zulip",), ["messaging-zulip"]),
], ids=["a revise leg", "a full run", "a util permission without util", "with util"])
def test_a_permission_is_taught_only_where_some_kind_can_exercise_it(
        make_routine, tmp_path, kinds, active, named):
    """A held permission is named, and its conduct shown, when a kind usable here reaches it.
    `recipe-authoring` gates a PATH and no kind, so nothing filters it."""
    ctx = prompt_ctx(make_routine, tmp_path)
    _permission_library(ctx)
    ctx.grants = GrantPolicy(actions=frozenset(kinds), active=active)
    text = capabilities_digest(ctx, set(kinds))
    assert f"Held permissions (conduct notes below): {', '.join(named) or '(none)'}." in text
    assert [slug for slug in PERMISSIONS if f"Conduct for {slug}." in text] == \
        [slug for slug in PERMISSIONS if slug in named]


# --- the models ----------------------------------------------------------------------------

def test_an_unresolvable_main_model_says_the_window_is_unknown(make_routine, tmp_path):
    """A run budgets its reads against this line, so a fault that would delete it is SAID, with
    its reason, and costs the run nothing else."""
    ctx = prompt_ctx(make_routine, tmp_path)

    def for_model(*_a):
        raise RuntimeError("endpoint 'claude-proxy' is unreachable")

    ctx.registry = SimpleNamespace(for_model=for_model)
    text = capabilities_digest(ctx)
    first = text.splitlines()[0]
    assert first.startswith("Model: ") and "UNKNOWN" in first
    assert "endpoint 'claude-proxy' is unreachable" in first
    assert "Action kinds usable this run:" in text


@pytest.mark.parametrize(("models", "line"), [
    ({}, "jev (text, default), vl8b (text + images, default for images)"),
    ({"decision": "vl8b"}, "jev (text), vl8b (text + images, default · default for images)"),
], ids=["the instance's default", "the routine's own role"])
def test_the_decision_models_a_run_reaches_are_named(make_routine, tmp_path, models, line):
    """Which models answer a typed question and what each takes, with the default THIS routine
    has. They are reached through a util, so a run without that kind is told of none, nor is one
    on an instance that has none."""
    ctx = prompt_ctx(make_routine, tmp_path)
    ctx.routine.models = models
    assert "Decision models" not in capabilities_digest(ctx)
    ctx.server.decision_endpoints = {
        "lanbox": DecisionEndpointConfig(name="lanbox", protocol="systemone",
                                         base_url="http://box:8790/v1"),
        "jev": DecisionEndpointConfig(name="jev", protocol="systemone")}
    ctx.server.decision_models = {
        "vl8b": DecisionModelConfig(name="vl8b", endpoint="lanbox", model="qwen3-vl",
                                    multimodal=True),
        "jev": DecisionModelConfig(name="jev", endpoint="jev", model="jev-latest")}
    ctx.server.decision_model, ctx.server.decision_media_model = "jev", "vl8b"
    assert f"Decision models: {line} — " in capabilities_digest(ctx)
    assert "Decision models" not in capabilities_digest(ctx, {"read_file", "finish"})


def test_the_model_line_names_every_trigger_that_archives_and_the_share_it_quotes(
        make_routine, tmp_path):
    """A run plans its durable writes against the trigger it is taught. The token threshold is
    almost never reached on a large window — the stage boundary is what fires there — so a line
    naming only the threshold sends a run into a lossy pass it did not expect."""
    from rsched.engine.prompt.window import _BUDGET_SHARE

    ctx = prompt_ctx(make_routine, tmp_path)
    ref = SimpleNamespace(endpoint="prox", model="big", context_tokens=1_000_000,
                          multimodal=False)
    ctx.registry = SimpleNamespace(for_model=lambda *_a: ("prox", ref))
    line = _line(capabilities_digest(ctx), "Model: ")
    assert "60-80%" in line                                   # the size gate
    assert "STAGE BOUNDARY" in line                           # engine/context/boundary.py
    assert f"{round(_BUDGET_SHARE * 100)}% of the tokens left" in line   # window.py's own share
    assert "BEFORE you leave a stage" in line


# --- the secrets, the machines, the patterns -----------------------------------------------

def test_the_provisioned_secrets_are_named_and_never_shown(make_routine, tmp_path):
    """NAMES only, so a run knows which credentials exist; an empty store has no line (D46)."""
    ctx = prompt_ctx(make_routine, tmp_path)
    assert "Secrets provisioned" not in capabilities_digest(ctx)
    secret_store.set_secret("DEEPGRAM_API_KEY", "super-secret-value-123")
    secret_store.set_secret("NOTION_TOKEN", "another-secret")
    text = capabilities_digest(ctx)
    line = _line(text, "Secrets provisioned in the central store")
    assert "DEEPGRAM_API_KEY" in line and "NOTION_TOKEN" in line
    assert "super-secret-value-123" not in text and "another-secret" not in text


def _bound(ctx, share: str = "") -> None:
    ctx.routine.machines = ["gpu"]
    ctx.server.machines = {"gpu": SimpleNamespace(
        name="gpu", host="h", user="u", port=22, host_key="", workdir="", share=share,
        description="the GPU box", tags=["cuda"], key_var="K")}


def test_a_bound_machine_is_in_the_composed_prompt_of_a_conversation_too(make_routine, tmp_path):
    """The binding reaches the prompt whatever kind of run it is, an unbound one has no row, and
    a run that cannot call the util that reaches it is not told of it (D216)."""
    ctx = prompt_ctx(make_routine, tmp_path)
    ctx.server.conversations_home = ctx.routine.dir.parent

    def prompt(kinds=None) -> str:
        return build_system_prompt(ctx, "## Run flow", "train the model", "digest", [], kinds)

    assert "Remote machines this routine is bound to" not in prompt()
    _bound(ctx)
    bound = prompt()
    assert "Remote machines this routine is bound to" in bound
    assert "- gpu — the GPU box [cuda]" in bound
    assert "the GPU box" not in prompt({"read_file", "finish"})


def test_a_machine_row_states_the_share_this_run_has_not_the_one_configured(
        make_routine, tmp_path):
    """A share is advertised once it is proven live; one that did not come up says so and why,
    and the machine stays bound for compute (R514)."""
    ctx = prompt_ctx(make_routine, tmp_path)
    _bound(ctx, share="/srv")
    ctx.mounted_shares, ctx.unavailable_shares = {"gpu"}, {}
    live = _line(capabilities_digest(ctx), "- gpu — the GPU box")
    assert "files mounted at mnt/gpu/" in live and "NOT MOUNTED" not in live
    ctx.mounted_shares, ctx.unavailable_shares = set(), {"gpu": "sshfs failed: host down"}
    dead = _line(capabilities_digest(ctx), "- gpu — the GPU box")
    assert "SHARE NOT MOUNTED this run (sshfs failed: host down)" in dead
    assert "there is no mnt/gpu/ directory" in dead
    assert "files mounted at" not in dead


def test_the_workflow_patterns_are_slugs_with_a_route_to_what_each_covers(
        make_routine, tmp_path, monkeypatch):
    """A description is one read away, so the always-on prompt carries the names alone — and only
    for a run that may start a child."""
    ctx = prompt_ctx(make_routine, tmp_path)
    monkeypatch.setattr("rsched.library.workflows.list_workflows", lambda _home: [
        {"slug": "answer-a-mailbox", "description": "Serve one mailbox."},
        {"slug": "train-a-model", "description": "Advance a model."}])
    text = capabilities_digest(ctx, {"child", "util"})
    assert "answer-a-mailbox, train-a-model" in text and "workflows/<slug>" in text
    assert "Serve one mailbox" not in text
    assert "answer-a-mailbox" not in capabilities_digest(ctx, {"util"})
