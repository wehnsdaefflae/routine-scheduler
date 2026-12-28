"""An approval 'for the rest of this run' covers that run's later writes and nothing else: it is never
a capability, never inherited by a child and gone with the run."""

from types import SimpleNamespace

import pytest

from rsched.engine.actions import authoring
from rsched.engine.children.build import inheritable_resources
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.sandbox.machine.place import Place

BODY = '''"""sample — test.
usage: gu sample
tags: test
net: none
fs: roots
"""
'''
SCOPED = "approve this kind for the rest of this run"


@pytest.mark.parametrize(("answer", "expected"), [(SCOPED, 1), ("approve", 2),
    ("  APPROVE THIS KIND FOR THE REST OF THIS RUN  ", 1),
    (SCOPED + ", except other utils", 2)])
def test_only_the_exact_scoped_answer_spares_the_second_question(tmp_path, monkeypatch, answer,
                                                                 expected):
    """The scope is an answer the user picks: a plain approval, or the scope with a condition
    typed after it, covers one write, and a fresh run asks again."""
    prompts = []
    tests = []
    ctx = SimpleNamespace(depth=0, server=SimpleNamespace(
        libraries_home=tmp_path, libraries_remote="", sandbox="off",
        routines_home=None),
        grants=GrantPolicy(confirm="always"), granted_now=set(), aborted=lambda: False,
        place=Place("routines", "r", whole=False))
    loop = SimpleNamespace(ctx=ctx)
    monkeypatch.setattr(authoring.library, "ensure_library", lambda *a, **k: None)
    monkeypatch.setattr(authoring.library, "exists", lambda *a: False)
    monkeypatch.setattr(authoring.library, "write_util_file", lambda *a: None)
    monkeypatch.setattr(authoring.libgit, "commit", lambda *a, **k: None)
    monkeypatch.setattr(authoring, "_impact_note", lambda *a: "")

    def selftest(*args, **kwargs):
        tests.append(True)
        return True, "ok"

    def ask(*args, **kwargs):
        prompts.append(args[1])
        return {"answered": True, "answer": answer}

    # the selftest runs inside the staged transaction, on the candidate under a throwaway slug
    monkeypatch.setattr(authoring.utils_stage.utils_run, "selftest", selftest)
    monkeypatch.setattr(authoring, "handle_ask", ask)
    action = {"kind": "write_util", "name": "sample", "content": BODY}
    assert authoring.handle_write_util(loop, action, 0.01)["selftest_ok"]
    assert authoring.handle_write_util(loop, action, 0.01)["selftest_ok"]
    assert len(prompts) == expected
    assert len(tests) == 2
    assert SCOPED in prompts[0]["options"]
    assert not GrantPolicy().with_overlay(ctx.granted_now, set()).actions
    assert inheritable_resources(ctx.granted_now, set()) == set()
    ctx.granted_now = set()
    assert authoring.handle_write_util(loop, action, 0.01)["selftest_ok"]
    assert len(prompts) == expected + 1
