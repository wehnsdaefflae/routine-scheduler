"""The `desktop` util (`util-seed/utils/desktop`) without a desktop: what it sends with a request,
and what it says about the one it drives. Every command's round trip is its own `--selftest`."""

from __future__ import annotations

import io
import urllib.error

import pytest

from rsched.utils.header import parse_header
from seed_utils import load_seed_util

VM = {"ready": True, "up_s": 300, "idle_s": 60, "shares": []}


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DESKTOP_VM_TOKEN", "t")
    monkeypatch.delenv("DESKTOP_HEADLESS", raising=False)
    return load_seed_util("desktop")


def _status(monkeypatch, desktop, capsys, vm) -> str:
    monkeypatch.setattr(desktop, "call", lambda op: {
        "name": "routines--t", "slots": 2, "idle_limit_s": 1200, "fleet": [], "vm": vm})
    assert desktop.main(["status"]) == 0
    return capsys.readouterr().out.strip()


def test_status_says_when_a_desktop_has_no_screen(monkeypatch, desktop, capsys):
    """The mode is fixed at boot, so asking for headless is not proof of having it."""
    watched = ("routines--t: desktop running (up 5 min, idle 1 min, stops after 20 min idle); "
               "0/2 desktops in use")
    assert _status(monkeypatch, desktop, capsys, {**VM, "headless": False}) == watched
    assert "headless: no screen to watch" in _status(monkeypatch, desktop, capsys,
                                                     {**VM, "headless": True})


def _door(monkeypatch, desktop, answer) -> list[dict[str, str]]:
    """Stand in for the broker's door: the headers of each request, checked for a live proof."""
    asked: list[dict[str, str]] = []

    def urlopen(request, timeout):
        headers = {k.lower(): v for k, v in request.header_items()}
        name, _, value = headers["x-desktop-proof"].partition(":")
        assert (desktop.Path(headers["x-desktop-workdir"]) / name).read_text() == value
        asked.append(headers)
        return answer(request)

    monkeypatch.setattr(desktop.urllib.request, "urlopen", urlopen)
    return asked


@pytest.mark.parametrize(("setting", "sent"), [("1", "1"), ("true", "1"), ("0", None), ("", None)])
def test_headless_is_asked_for_through_the_environment(monkeypatch, desktop, setting, sent):
    asked = _door(monkeypatch, desktop, lambda request: io.BytesIO(b"{}"))
    monkeypatch.setenv("DESKTOP_HEADLESS", setting)
    assert desktop.call("shot") == {}
    assert asked[0].get("x-desktop-headless") == sent


def test_a_refused_request_leaves_no_proof_behind(monkeypatch, desktop, tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()

    def refuse(request):
        raise urllib.error.HTTPError(request.full_url, 503, "busy", {},
                                     io.BytesIO(b'{"error": "every slot is taken"}'))

    asked = _door(monkeypatch, desktop, refuse)
    with pytest.raises(desktop.Failure, match="no desktop available right now: every slot"):
        desktop.call("mount", folder_proof=folder)
    assert "x-desktop-folder-proof" in asked[0]
    assert [p.name for p in tmp_path.rglob("*")] == ["folder"]


def test_every_command_is_answered_and_shown_in_the_usage_block(desktop):
    """A caller is shown the usage block alone, so a command missing there is never called."""
    commands = next(a.choices for a in desktop.parser()._actions if a.dest == "cmd")
    usage = parse_header(desktop.Path(desktop.__file__).read_text(encoding="utf-8"))["usage"]
    for name, parser in commands.items():
        assert callable(parser.get_default("run")), name
        assert f" {name}" in usage, name
