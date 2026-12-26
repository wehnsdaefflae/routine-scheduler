"""A library document's save, history and deletion live in the ONE library repository."""

from __future__ import annotations

from rsched.git import libgit
from rsched.utils import library
from run_builders import git_in
from servers import LIBRARY_SEED


def test_a_saved_rule_is_committed_and_shows_its_history(api_client):
    client, _tmp_path = api_client
    home = client.app.state.server.libraries_home
    library.ensure_library(home)
    source = min((LIBRARY_SEED / "rules").glob("*.md"))
    text, slug = source.read_text(encoding="utf-8"), source.stem
    saved = client.put(f"/api/library/rules/{slug}", json={"content": text})
    assert saved.status_code == 200, saved.text
    subject = f"edit rule {slug} via web"
    assert [row["subject"] for row in libgit.git_log(home, f"rules/{slug}.md")] == [subject]
    served = client.get(f"/api/library/rules/{slug}").json()["log"]
    assert [row["subject"] for row in served] == [subject]
    assert client.delete(f"/api/library/rules/{slug}").status_code == 200
    assert git_in(home, "status", "--porcelain").stdout == ""
