"""A recipe may not name a tool, and the write path is where that is REFUSED (b12). The standing order has been in the rule library and in `lint/toolnames.py` for weeks and was still breached by 7 files across 5 routines, because `rsched validate` only reports to whoever runs it while a recipe is written by a revise leg, by routine-improver and by the routine itself — so the refusal belongs at the write, which is also the one moment the writer can fix it for free; what it must NOT do is block the repair of a breach that was already there, or judge a document whose subject matter IS the tool."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.engine.files import recipeprose
from rsched.engine.files.editfile import do_edit_file
from rsched.engine.files.fileops import do_write_file


def _ctx(tmp_path):
    """The narrowest RunContext stand-in the two write handlers actually touch — the same
    shape `test_fileformat` builds, kept local because `tests/` is not a package.
    """
    return SimpleNamespace(routine=SimpleNamespace(dir=tmp_path, slug="prose"),
                           server=SimpleNamespace(routines_home=tmp_path / "routines"),
                           write_roots=lambda: [tmp_path], grants=None, depth=0,
                           run_dir=tmp_path / "runs" / "20260101-000000",
                           root_run_dir=tmp_path / "runs" / "20260101-000000",
                           seen_paths=set())


CALL = "Send it with `util name=mail`.\n"
CAPABILITY = "Send it through the mail-sending capability.\n"


@pytest.mark.parametrize(("name", "is_recipe"), [
    ("main.md", True),
    ("stages/build.md", True),
    ("stages/close-out.md", True),
    ("state/notes.md", False),
    ("tuning.yaml", False),
    ("artifacts/report.md", False),
    ("scripts/queue.py", False),
    ("stages/fixtures.yaml", False),
    ("stages/helper.py", False),
])
def test_only_a_recipe_document_is_gated(tmp_path, name, is_recipe):
    """What the gate covers: `main.md` and the stage modules beside it. A note, an artifact,
    the routine's own scripts and its tuning are not instructions to a run, so naming a tool
    in one is not the breach — and gating them would make the order unreadable.
    """
    assert recipeprose.is_recipe(tmp_path / name) is is_recipe


def test_a_new_recipe_naming_a_tool_is_refused_with_the_wording_to_use(tmp_path):
    """The refusal has to teach, because it arrives instead of the write: it says what the
    order is, that the file is untouched, which tool it saw, and what to write instead.
    """
    err = recipeprose.refusal(tmp_path / "main.md", "", f"## Do\n{CALL}")

    assert err
    assert "UNCHANGED on disk" in err
    assert "`mail`" in err
    assert "CAPABILITY" in err and "live catalog" in err


def test_the_capability_wording_passes(tmp_path):
    assert recipeprose.refusal(tmp_path / "main.md", "", f"## Do\n{CAPABILITY}") is None


def test_a_breach_that_was_already_there_does_not_block_the_repair(tmp_path):
    """The one thing a write-time refusal must never do. 7 live recipes hold a breach today;
    refusing every edit to them would make them unmaintainable, and refusing the edit that
    REMOVES the breach would be perverse. Only a NEW tool name is refused.
    """
    before = f"## Do\n{CALL}"
    assert recipeprose.refusal(tmp_path / "main.md", before, before + "More prose.\n") is None
    assert recipeprose.refusal(tmp_path / "main.md", before, f"## Do\n{CAPABILITY}") is None
    assert recipeprose.refusal(tmp_path / "main.md", before,
                               before + "Also `gu discord`.\n"), "a SECOND tool is new"


def test_the_catalog_meta_verbs_are_not_tools(tmp_path):
    """Prose telling a run to look a capability up in the catalog is the opposite of the
    breach, so `util name=list` and `util name=search` are not findings.
    """
    text = "Find the one for the need (`util name=search`), then `util name=list` it.\n"
    assert recipeprose.refusal(tmp_path / "main.md", "", text) is None


def test_write_file_refuses_a_recipe_that_names_a_tool(tmp_path, monkeypatch):
    """Through the real action, which is where the operator put the check."""
    ctx = _ctx(tmp_path)
    obs = do_write_file({"kind": "write_file", "path": "main.md",
                         "content": f"# Job\n{CALL}"}, ctx)

    assert "names the tool" in obs.get("error", "")
    assert not (tmp_path / "main.md").exists(), "the file is untouched, as the refusal says"

    ok = do_write_file({"kind": "write_file", "path": "main.md",
                        "content": f"# Job\n{CAPABILITY}"}, ctx)
    assert "error" not in ok
    assert (tmp_path / "main.md").read_text() == f"# Job\n{CAPABILITY}"


def test_edit_file_refuses_the_same_way_and_leaves_the_file_alone(tmp_path):
    """The other half of the recipe-authoring path: a revise leg edits in place, one anchor at
    a time, and never reads the finished document back — which is exactly how the breaches
    landed.
    """
    ctx = _ctx(tmp_path)
    stages = tmp_path / "stages"
    stages.mkdir()
    (stages / "build.md").write_text(f"# Build\n{CAPABILITY}")

    obs = do_edit_file({"kind": "edit_file", "path": "stages/build.md",
                        "anchor": CAPABILITY.strip(), "replacement": CALL.strip()}, ctx)

    assert "names the tool" in obs.get("error", "")
    assert (stages / "build.md").read_text() == f"# Build\n{CAPABILITY}"


def test_a_non_recipe_write_is_never_judged(tmp_path):
    """A note recording how a past finding was produced names the tool because the name is what
    the sentence is about. The gate must not reach it.
    """
    ctx = _ctx(tmp_path)
    (tmp_path / "state").mkdir()
    obs = do_write_file({"kind": "write_file", "path": "state/notes.md",
                         "content": f"What I ran: {CALL}"}, ctx)

    assert "error" not in obs
    assert (tmp_path / "state" / "notes.md").read_text() == f"What I ran: {CALL}"


def test_a_lint_defect_can_never_block_a_write(tmp_path, monkeypatch):
    """The gate's own failure mode, which has to be the safe one: a run must stay able to write
    its recipe even if the checker raises, because the alternative is a routine that cannot be
    revised at all.
    """
    def boom(*_a, **_k):
        raise RuntimeError("the linter is broken")

    monkeypatch.setattr("rsched.lint.toolnames.tool_names", boom)
    assert recipeprose.refusal(tmp_path / "main.md", "", f"## Do\n{CALL}") is None
