"""A web-side config edit commits the config files it wrote and nothing else
(`web/routines_common._git_commit`)."""
from __future__ import annotations

from types import SimpleNamespace

from rsched.git import libgit
from rsched.web.routines.routines_common import _git_commit


def test_a_config_edit_commits_only_the_config_never_the_runs_files(tmp_path):
    """A run's state is its own autocommit's. Swept into a `routine.yaml edit via web` commit it
    rode the wrong message and passed the autocommit's size ceiling — that is how a 62 MB
    monitor log entered a routine's history."""
    d = tmp_path / "r"
    d.mkdir()
    (d / "routine.yaml").write_text("slug: r\n", encoding="utf-8")
    libgit.init_repo(d, first_commit="init", push_hook=False)
    (d / "routine.yaml").write_text("slug: r\nrules: [x]\n", encoding="utf-8")
    (d / "state").mkdir()
    (d / "state" / "samples.jsonl").write_text("{}\n", encoding="utf-8")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        server=SimpleNamespace(routines_home=tmp_path))))
    _git_commit(request, d, "routine.yaml edit via web (rules)")
    changed = libgit.git(d, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert changed == ["routine.yaml"]
    assert libgit.git(d, "status", "--porcelain").stdout.strip() == "?? state/"
