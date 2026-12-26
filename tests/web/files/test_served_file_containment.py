"""No file route reaches outside its roots. The four ways out are each tried on every route that takes
a path: `..`, an absolute path, a link that leads out, and a directory swapped for such a link
after the check. A util may write where these files lie and hold the token that reads them, so
containment is proven on the file as opened, never on the path that was checked.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from rsched.core import paths
from rsched.web.files import artifacts
from rsched.web.routines import files
from run_builders import mk_run

SECRET = "token: the-operator-primary-token\n"
TS = "20260707-081500"

#: Every GET route that serves a file named by the caller, and a directory it does serve from.
ROUTES = {
    "/api/routines/racer/artifact": "artifacts",
    "/api/routines/racer/attachment": "attachments",
    "/api/routines/racer/file": "notes",
    f"/api/runs/racer:{TS}/file": "artifacts",
    "/api/conversations/racer/file": "attachments",
}


@pytest.fixture
def outside(tmp_path) -> Path:
    """A directory no route may reach, holding what a util would love to read."""
    d = tmp_path / "daemon-config"
    d.mkdir()
    (d / "config.yaml").write_text(SECRET, encoding="utf-8")
    return d


@pytest.fixture
def client(api_client, make_routine, outside):
    """The app over a routine and a conversation called `racer`, each with a harmless
    `<dir>/d/config.yaml` in every directory a route serves from, and a link beside it that leads
    to the secret one."""
    c, _ = api_client
    routine_dir = make_routine(slug="racer")
    conversation = c.app.state.server.conversations_home / "racer"
    conversation.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(routine_dir, conversation)
    mk_run(routine_dir, TS, "finished")
    for base in (routine_dir, conversation):
        for sub in set(ROUTES.values()):
            (base / sub / "d").mkdir(parents=True)
            (base / sub / "d" / "config.yaml").write_text("harmless\n", encoding="utf-8")
            (base / sub / "link.yaml").symlink_to(outside / "config.yaml")
            (base / sub / "linked").symlink_to(outside, target_is_directory=True)
    return c


def _ways_out(sub: str, outside: Path) -> list[str]:
    """Paths naming the secret file: from every depth a route may resolve against, absolutely, and
    through both links."""
    climbs = [f"{'../' * n}{outside.name}/config.yaml" for n in range(1, 8)]
    return [*climbs, *(f"{sub}/d/{climb}" for climb in climbs), str(outside / "config.yaml"),
            f"{sub}/link.yaml", f"{sub}/linked/config.yaml"]


@pytest.mark.parametrize("url", ROUTES)
def test_no_path_leads_a_file_route_out(client, outside, url):
    sub = ROUTES[url]
    assert "harmless" in client.get(url, params={"path": f"{sub}/d/config.yaml"}).text
    for path in _ways_out(sub, outside):
        r = client.get(url, params={"path": path})
        assert r.status_code in (400, 404), (path, r.text)
        assert "primary-token" not in r.text, path


def _swap_after(monkeypatch, module, name: str, directory: Path, target: Path) -> None:
    """Wrap a containment check so that the directory it passed becomes a link to `target` the
    moment it has first PASSED: the util's move."""
    original = getattr(module, name)

    def checked_then_swapped(*args, **kwargs):
        result = original(*args, **kwargs)
        if result and directory.is_dir() and not directory.is_symlink():
            shutil.rmtree(directory)
            directory.symlink_to(target, target_is_directory=True)
        return result

    monkeypatch.setattr(module, name, checked_then_swapped)


@pytest.mark.parametrize(("url", "module", "check"), [
    ("/api/routines/racer/artifact", artifacts, "_resolve_deliverable"),
    ("/api/routines/racer/attachment", artifacts, "_resolve_deliverable"),
    ("/api/routines/racer/file", files, "resolve_rel"),
    (f"/api/runs/racer:{TS}/file", paths, "within"),
    ("/api/conversations/racer/file", artifacts, "_resolve_deliverable"),
])
def test_a_directory_swapped_out_after_its_check_is_not_served(client, tmp_path, monkeypatch,
                                                               outside, url, module, check):
    sub = ROUTES[url]
    home = client.app.state.server.conversations_home if "conversations" in url \
        else tmp_path / "routines"
    directory = home / "racer" / sub / "d"
    _swap_after(monkeypatch, module, check, directory, outside)
    r = client.get(url, params={"path": f"{sub}/d/config.yaml"})
    assert directory.is_symlink(), "the swap never landed"
    assert r.status_code in (400, 404)
    assert "primary-token" not in r.text


def test_no_delete_leads_out(client, tmp_path, monkeypatch, outside):
    """The operator's click with the swap landing under it would remove the same-named file
    wherever the link points; `attachments/` is served but holds the user's uploads, so it is no
    more removable than the config."""
    url = "/api/routines/racer/artifacts"
    routine_dir = tmp_path / "routines" / "racer"
    for path in [*_ways_out("artifacts", outside), "artifacts/../routine.yaml",
                 "attachments/d/config.yaml"]:
        assert client.delete(url, params={"path": path}).status_code in (400, 404), path
    _swap_after(monkeypatch, artifacts, "_resolve_deliverable", routine_dir / "artifacts" / "d",
                outside)
    r = client.delete(url, params={"path": "artifacts/d/config.yaml"})
    assert r.status_code == 400
    assert (outside / "config.yaml").read_text(encoding="utf-8") == SECRET
    assert (routine_dir / "routine.yaml").is_file()
    assert (routine_dir / "attachments" / "d" / "config.yaml").is_file()


def test_a_fifo_is_refused_rather_than_holding_a_worker(client, tmp_path):
    """Opened plainly, a pipe nobody writes to would block the request for good."""
    os.mkfifo(tmp_path / "routines" / "racer" / "notes" / "pipe")
    assert client.get("/api/routines/racer/file", params={"path": "notes/pipe"}).status_code == 404
