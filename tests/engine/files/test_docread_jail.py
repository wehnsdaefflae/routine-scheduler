"""Where a document's conversion is written: outside every sealed directory of the routine, in the
one place the util's own jail can write."""

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from docread_builders import docread_ctx, text_pdf
from helpers import server_config
from jail_builders import base_spec, needs_landlock, run_jailed
from rsched.core.paths import within
from rsched.engine.files import docread, read
from rsched.sandbox import ownseal, rootseal, sandbox
from rsched.utils import calltree

MARKDOWN = "<!-- page 1 of 1 -->\nClause one applies.\n"

#: The util's own `--out` write, as `doc-read.write_atomic` does it: a temp file BESIDE the
#: target, then a rename over it. The parent directory is what needs the CREATE right.
WRITE_BESIDE = """
import os, sys, tempfile
target = sys.argv[1]
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target),
                           prefix="." + os.path.basename(target) + ".")
with os.fdopen(fd, "w") as fh:
    fh.write("converted")
os.replace(tmp, target)
"""


def _converter(routine_dir: Path, monkeypatch):
    """`utils_run.run_util` as the JAIL answers it — the one seam the engine's call passes
    through, so the `--out` path under test is the one `docread` really builds.
    """
    state = SimpleNamespace(outs=[])

    def fake(home, name, args, **kw):
        out = Path(args[args.index("--out") + 1])
        state.outs.append(out)
        for sealed in (routine_dir / n for n in ownseal.sealed_names(recipe_unlocked=True)):
            if within(sealed, out):
                return 1, "", (f"error: could not convert {args[0]}: [Errno 13] Permission "
                               f"denied: '{out}'")
        out.write_text(MARKDOWN, encoding="utf-8")
        return 0, json.dumps({"source": args[0], "format": "pdf", "pages": [1, 1],
                              "pages_total": 1, "capped": False, "next_page": None,
                              "no_text_layer": [], "blank": [], "page_lines": [[1, 1]],
                              "chars": len(MARKDOWN), "out": str(out)}), ""

    monkeypatch.setattr(docread.utils_run, "run_util", fake)
    monkeypatch.setattr(docread.calltree, "util_needs",
                        lambda home, name: calltree.UtilNeeds(set(), True, set(), True, ()))
    monkeypatch.setattr(docread.library, "exists", lambda home, name: name == "doc-read")
    monkeypatch.setattr(docread.sandbox, "policy_for_ctx", lambda ctx: "the run's policy")
    return state


def _run_ctx(tmp_path: Path):
    ctx = docread_ctx(tmp_path)
    ctx.aborted = lambda: False
    ctx.server = server_config(libraries_home=tmp_path / "libraries")
    return ctx


def test_the_conversion_destination_is_outside_every_sealed_dir(tmp_path, monkeypatch):
    """`--out` may not name a path inside ANY sealed child of the routine dir, and its parent
    must be somewhere the util jail actually mounts read-write.
    """
    state = _converter(tmp_path, monkeypatch)
    text_pdf(tmp_path / "fresh.pdf", ["Clause one applies."])
    docread.converted(_run_ctx(tmp_path), tmp_path / "fresh.pdf", "pdf")
    assert len(state.outs) == 1
    out = state.outs[0]
    for name in ownseal.sealed_names(recipe_unlocked=True):
        assert not within(tmp_path / name, out), f"--out lands in the sealed {name}"
    assert not within(tmp_path, out), "--out lands inside the routine dir, which is not writable"
    rw = sandbox.toolchain()[1]
    assert any(within(Path(root), out) for root in rw), (
        f"{out} is under none of the jail's read-write roots {rw}")


def test_a_never_converted_document_reads_as_markdown(tmp_path, monkeypatch):
    """Over a document this routine never converted, `read_file` returns Markdown, and the drop
    directory is gone afterwards."""
    state = _converter(tmp_path, monkeypatch)
    text_pdf(tmp_path / "contract.pdf", ["Clause one applies."])
    ctx = _run_ctx(tmp_path)
    obs = read._read_one("contract.pdf", {}, ctx)
    assert "error" not in obs, obs
    assert obs["content"].splitlines() == MARKDOWN.splitlines()   # the window carries no \n tail
    assert obs["converted"]["from"] == "pdf"
    cache = tmp_path / docread.CACHE_DIR
    assert sorted(p.suffix for p in cache.iterdir()) == [".json", ".md"]
    assert not state.outs[0].parent.exists(), "the conversion's drop directory was left behind"
    assert read._read_one("contract.pdf", {}, ctx)["content"] == obs["content"]
    assert len(state.outs) == 1, "the second read was not served from the cache"


@needs_landlock
def test_the_real_jail_refuses_the_cache_and_permits_the_drop_dir(make_routine, tmp_path):
    """The kernel's own answer, with the own-dir mount shape the run's policy composes."""
    d = make_routine()
    (d / docread.CACHE_DIR).mkdir()
    drop = tmp_path / "drop"
    drop.mkdir()
    ro: list[str] = []
    rw: list[str] = []
    ls: list[str] = []
    ownseal.mount_own_dir(sandbox.SandboxPolicy(mode="permissive", own_dir=d), ro, rw, ls)
    spec = base_spec(str(drop), *rw)
    spec["ro"] = rootseal.resolved([*spec["ro"], *ro])
    spec["ls"] = ls
    sealed = run_jailed(spec, WRITE_BESIDE, str(d / docread.CACHE_DIR / "x.md"))
    assert sealed.returncode != 0 and "PermissionError" in sealed.stderr
    legal = run_jailed(spec, WRITE_BESIDE, str(drop / "x.md"))
    assert legal.returncode == 0, legal.stderr
    assert (drop / "x.md").read_text(encoding="utf-8") == "converted"
    assert tempfile.gettempdir() not in spec["rw"]       # the hole this test refuses to have
