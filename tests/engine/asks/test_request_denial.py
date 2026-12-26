"""Which access requests are refused before anyone is asked, and what each refusal names: the wrong
id, what the run already holds, what the user declined, what no grant could make usable."""

from __future__ import annotations

from types import SimpleNamespace

from request_loops import (
    request_action,
    request_loop,
)
from rsched.permissions.availability import request_denial
from rsched.permissions.grantpolicy import GrantPolicy

# ------------------------------------------------------------ request_denial validation


def test_request_denial_ignores_non_requests(tmp_path):
    assert request_denial(request_loop(tmp_path), {"say": "s", "kind": "util", "name": "x"}) == []
    assert request_denial(request_loop(tmp_path), {"say": "s", "kind": "ask_user",
                                            "question": "plain ask"}) == []


def test_a_child_run_cannot_request_access(tmp_path):
    problems = request_denial(request_loop(tmp_path, depth=1), request_action("util:discord"))
    assert problems and "child runs cannot request access" in problems[0]


def test_request_denial_teaches_the_grammar_on_a_bad_id(tmp_path):
    problems = request_denial(request_loop(tmp_path), request_action("gibberish"))
    assert problems and "not a grant-entity id" in problems[0]
    # a base action kind is not an entity — the grammar correction covers it too
    assert request_denial(request_loop(tmp_path), request_action("action:util"))


def test_request_denial_names_ungated_action_kinds(tmp_path):
    # 'create_routine' IS an action kind, just not a grantable one: a correction that only
    # recited the id grammar would read as contradicting itself and invite a retry
    problems = request_denial(request_loop(tmp_path), request_action("action:create_routine"))
    assert problems and "not grantable" in problems[0]
    assert "write_util" in problems[0]  # names the requestable kinds
    assert "not a grant-entity id" not in problems[0]


def test_request_denial_redirects_already_available_entities(tmp_path):
    g = GrantPolicy(actions=frozenset({"write_util"}),
                    utils=frozenset({"discord"}),
                    gated_utils={"discord": ("messaging-discord",)},
                    run_history="last")
    lp = request_loop(tmp_path, grants=g)
    assert "already enabled" in request_denial(lp, request_action("action:write_util"))[0]
    assert "already enabled" in request_denial(lp, request_action("util:discord"))[0]
    assert "already covers" in request_denial(lp, request_action("runs:last"))[0]
    # a deeper depth than currently held stays requestable
    assert request_denial(lp, request_action("runs:all")) == []


def test_holding_one_half_of_util_authoring_leaves_the_other_requestable(tmp_path):
    """Creating a util needs `write_util`, revising one `revise_util`, and the denial of each
    routes to a request for it; answering "already enabled" because the other half is held would be
    a dead end."""
    lp = request_loop(tmp_path, grants=GrantPolicy(actions=frozenset({"revise_util"})))
    assert request_denial(lp, request_action("action:write_util")) == []
    assert "already enabled" in request_denial(lp, request_action("action:revise_util"))[0]


def test_a_structural_kind_is_never_put_to_the_user(tmp_path):
    """`detach` is gated but structural: a root conversation holds it from setup and its
    handler refuses it anywhere else. A grant decision for it would cost the user a click for
    a capability no grant can make usable — and the teaching copy must not list it either."""
    problems = request_denial(request_loop(tmp_path), request_action("action:detach"))
    assert problems and "exists only in a root conversation" in problems[0]
    taught = request_denial(request_loop(tmp_path), request_action("action:create_routine"))[0]
    assert "write_util" in taught and "detach" not in taught


def test_request_denial_names_unreserved_and_missing_utils(tmp_path):
    from rsched.utils import library

    library.ensure_library(tmp_path / "lib")
    problems = request_denial(request_loop(tmp_path), request_action("util:no-such-util"))
    assert problems and "nothing to unlock" in problems[0]


def test_request_denial_honors_tombstones_and_now_denials(tmp_path):
    tomb = GrantPolicy(denied=frozenset({"util:discord"}),
                       gated_utils={"discord": ("messaging-discord",)})
    assert "PERMANENTLY declined" in request_denial(request_loop(tmp_path, grants=tomb),
                                                    request_action("util:discord"))[0]
    now = GrantPolicy(gated_utils={"discord": ("messaging-discord",)}).with_overlay(
        set(), {"util:discord"})
    assert "THIS RUN" in request_denial(request_loop(tmp_path, grants=now), request_action("util:discord"))[0]
    granted = GrantPolicy(gated_utils={"discord": ("messaging-discord",)}).with_overlay(
        {"util:discord"}, set())
    assert "already granted for this run" in request_denial(
        request_loop(tmp_path, grants=granted), request_action("util:discord"))[0]


def test_request_denial_guards_fs_entities(tmp_path):
    lp = request_loop(tmp_path)
    assert "never grantable" in request_denial(lp, request_action("fs-read:~/.ssh"))[0]
    inside = str(lp.ctx.routine.dir / "state")
    assert "own working directory" in request_denial(lp, request_action(f"fs-write:{inside}"))[0]
    covered = SimpleNamespace(grants={}, connections={}, machines=[],
                              fs_read_roots=[], fs_write_roots=[tmp_path / "proj"],
                              dir=tmp_path / "r")
    assert "already covered" in request_denial(
        request_loop(tmp_path, routine=covered), request_action(f"fs-write:{tmp_path / 'proj' / 'sub'}"))[0]
    assert request_denial(lp, request_action(f"fs-write:{tmp_path / 'elsewhere'}")) == []


def test_request_denial_checks_secret_connection_machine_registries(tmp_path, monkeypatch):
    from rsched.connections import store as oauth_store
    from rsched.secrets import store as secrets_mod

    lp = request_loop(tmp_path, machines={"lanbox": object()})
    monkeypatch.setattr(secrets_mod, "load_secrets", lambda: {"FOO_KEY": "x"})
    assert request_denial(lp, request_action("secret:FOO_KEY")) == []
    assert "not provisioned" in request_denial(lp, request_action("secret:MISSING_KEY"))[0]
    lp.ctx.routine.grants = {"secret:FOO_KEY": True}
    assert "already exposed" in request_denial(lp, request_action("secret:FOO_KEY"))[0]

    monkeypatch.setattr(oauth_store, "list_connections", list)
    assert "unknown connection provider" in request_denial(lp, request_action("connection:frobnitz"))[0]
    assert "no google account is connected" in request_denial(lp, request_action("connection:google"))[0]
    monkeypatch.setattr(oauth_store, "list_connections",
                        lambda: [{"provider": "google", "account": "a"},
                                 {"provider": "google", "account": "b"}])
    assert "several google accounts" in request_denial(lp, request_action("connection:google"))[0]
    monkeypatch.setattr(oauth_store, "list_connections",
                        lambda: [{"provider": "google", "account": "a"}])
    assert request_denial(lp, request_action("connection:google")) == []

    assert "no machine 'ghost'" in request_denial(lp, request_action("machine:ghost"))[0]
    assert request_denial(lp, request_action("machine:lanbox")) == []
    lp.ctx.routine.machines = ["lanbox"]
    assert "already bound" in request_denial(lp, request_action("machine:lanbox"))[0]


def test_request_ids_canonicalize_fs_paths(monkeypatch, tmp_path):
    """Ids are canonicalized where the request enters the pipeline: an fs entity asked
    as `~/…` must yield the SAME absolute id in the pending record, the web's config
    write and the run overlay — or the granted root never matches what the enforcers
    compare (write_roots/read_roots hold expanded absolute paths)."""
    from rsched.permissions.availability import request_ids

    monkeypatch.setenv("HOME", str(tmp_path))
    assert request_ids({"request": "fs-write:~/proj"}) == [f"fs-write:{tmp_path / 'proj'}"]
    # non-fs ids pass unchanged; a malformed id passes RAW so request_denial can teach it
    assert request_ids({"request": ["util:discord", "gibberish"]}) \
        == ["util:discord", "gibberish"]
