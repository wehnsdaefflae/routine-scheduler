"""The agent of one screen (deploy/machine/guest/agent): its pure half, and its door over a real
Unix socket."""
from __future__ import annotations

import http.client
import json
import socket
import stat
import threading
from pathlib import Path

import pytest

import machine_guest_builders  # noqa: F401 — puts the guest's package on the path

from machine.guest.agent import __main__ as agent  # isort: skip
from machine.guest.agent import a11y, desktop, screen, xctl  # isort: skip

SCREEN_MD = Path(__file__).resolve().parents[2] / "deploy" / "machine" / "guest" / "SCREEN.md"

# ---- input -----------------------------------------------------------------------------------


def test_a_modified_double_click_holds_the_modifier_around_the_clicks():
    argv = xctl.click_argv(10, 20, count=2, mods=["Ctrl", "shift"])
    assert argv[:5] == ["xdotool", "mousemove", "--sync", "10", "20"]
    assert argv[5:9] == ["keydown", "ctrl", "keydown", "shift"]
    assert argv[9:15] == ["click", "--repeat", "2", "--delay", "80", "1"]
    assert argv[15:] == ["keyup", "shift", "keyup", "ctrl"]


@pytest.mark.parametrize("kwargs", [{"button": "fourth"}, {"count": 4}, {"mods": ["hyper"]}])
def test_an_input_that_names_nothing_real_is_refused_before_anything_runs(kwargs):
    with pytest.raises(xctl.InputError):
        xctl.click_argv(1, 1, **kwargs)


@pytest.mark.parametrize("point", [(-1, 5), ("a", 5), (None, 5)])
def test_a_point_off_screen_or_not_a_number_is_refused(point):
    with pytest.raises(xctl.InputError):
        xctl.move_argv(*point)


def test_a_drag_presses_travels_in_steps_and_releases_where_it_was_aimed():
    steps = xctl.drag_argvs(0, 0, 120, 60, mods=["alt"])
    assert steps[0] == ["xdotool", "mousemove", "--sync", "0", "0"]
    assert steps[1] == ["xdotool", "keydown", "alt", "mousedown", "1"]
    moves = steps[2:-1]
    assert len(moves) == xctl.DRAG_STEPS
    assert moves[-1] == ["xdotool", "mousemove", "120", "60"]
    assert steps[-1] == ["xdotool", "mouseup", "1", "keyup", "alt"]


def test_scroll_direction_follows_the_sign():
    argv = xctl.scroll_argv(5, 5, dy=-3, dx=2)
    assert argv[argv.index("click") + 5] == xctl.WHEEL["up"]
    assert argv[-1] == xctl.WHEEL["right"]
    with pytest.raises(xctl.InputError):
        xctl.scroll_argv(5, 5)


def test_a_key_chord_is_a_keysym_list_never_a_command_line():
    assert xctl.key_argv(["ctrl+shift+t", "Return"])[-2:] == ["ctrl+shift+t", "Return"]
    for bad in (["rm -rf /"], ["ctrl+"], [], ["a;b"]):
        with pytest.raises(xctl.InputError):
            xctl.key_argv(bad)


# ---- windows ---------------------------------------------------------------------------------

XWININFO = """
xwininfo: Window id: 0x1a00003 "Untitled 1 - Mousepad"

  Absolute upper-left X:  5
  Absolute upper-left Y:  56
  Relative upper-left X:  5
  Relative upper-left Y:  29
  Width: 640
  Height: 480
"""


def test_window_geometry_is_read_from_xwininfo_and_widened_to_the_outer_frame():
    """wmctrl -G and xdotool both said 10,85 for this window; it is drawn at 5,56."""
    client = xctl.parse_xwininfo(XWININFO)
    extents = xctl.parse_extents("_NET_FRAME_EXTENTS(CARDINAL) = 5, 5, 29, 5")
    assert client == (5, 56, 640, 480)
    assert xctl.outer_box(client, extents) == (0, 27, 650, 514)
    assert xctl.parse_extents("_NET_FRAME_EXTENTS:  not found.") == (0, 0, 0, 0)


def test_wmctrl_rows_keep_titles_with_spaces():
    rows = xctl.parse_wmctrl("0x01e00003  0 567    desktop Window manager - Wikipedia\n"
                             "0x00c00003 -1 0      desktop xfce4-panel\n")
    assert rows[0] == {"id": "0x01e00003", "desktop": 0, "pid": 567,
                       "title": "Window manager - Wikipedia"}
    assert rows[1]["desktop"] == -1


def test_resize_converts_the_outer_size_wmctrl_would_apply_to_the_client():
    """wmctrl places the outer frame but sizes the client, so a resize to the size `windows`
    printed would grow the window by its decorations if passed through."""
    argv = xctl.window_argv("resize", "0x1", w=710, h=534, extents=(5, 5, 29, 5))
    assert argv[-1] == "0,-1,-1,700,500"
    assert xctl.window_argv("move", "0x1", x=200, y=100)[-1] == "0,200,100,-1,-1"
    with pytest.raises(xctl.InputError):
        xctl.window_argv("move", "0x1")
    with pytest.raises(xctl.InputError):
        xctl.window_argv("focus", "Mousepad")


# ---- overlays --------------------------------------------------------------------------------


def test_a_zoom_at_the_edge_keeps_its_size_and_stays_on_screen():
    assert screen.zoom_box(5, 5, 100, (1280, 800)) == (0, 0, 200, 200)
    assert screen.zoom_box(1279, 799, 100, (1280, 800)) == (1080, 600, 1280, 800)
    assert screen.zoom_box(640, 400, 1, (1280, 800))[2] - screen.zoom_box(
        640, 400, 1, (1280, 800))[0] == 2 * screen.ZOOM_MIN_RADIUS


def test_zoom_grid_lines_are_round_screen_coordinates():
    step = screen.zoom_step(60)
    assert step == 20
    assert screen.grid_lines(240, 360, step) == [240, 260, 280, 300, 320, 340]


def test_mark_tags_never_cover_one_another():
    taken: list[tuple[int, int, int, int]] = []
    for rect in ((0, 0, 102, 26), (0, 0, 1280, 800), (2, 2, 50, 20)):
        tx, ty = screen.label_box(rect, 20, 16, (1280, 800), taken)
        box = (tx, ty, tx + 20, ty + 16)
        assert not any(screen._overlaps(box, t) for t in taken), (rect, box, taken)
        assert tx >= 0 and ty >= 0
        taken.append(box)


# ---- the accessibility filter ----------------------------------------------------------------

SCREEN = (1280, 800)


def node(role, name="", *, x=10, y=10, w=40, h=20, actions=(), focusable=False):
    return {"role": role, "name": name, "x": x, "y": y, "w": w, "h": h, "showing": True,
            "actions": list(actions), "focusable": focusable}


@pytest.mark.parametrize(("info", "kept"), [
    (node("push button", "Save", actions=["press"]), True),
    (node("push button", "", actions=["press"]), True),          # an icon a shot can show
    (node("link", "Donate", actions=["jump"]), True),
    (node("section", "", actions=["clickAncestor"]), False),      # Firefox's noise
    (node("landmark", "Site", actions=["clickAncestor"]), False),
    (node("section", "Menu", actions=["click"]), True),           # a named, clickable container
    (node("frame", "Firefox", w=1280, h=749, focusable=True), False),
    (node("frame", "Firefox", w=1280, h=749, actions=["click"]), False),
    (node("document web", "Window manager", actions=["click"]), False),
    (node("table cell", ""), False),
    (node("table cell", "Desktop"), True),
    (node("heading", "Window manager"), False),                   # words only with `all`
])
def test_only_things_a_person_operates_become_elements(info, kept):
    assert a11y.keep(info, everything=False, screen=SCREEN, clip=None) is kept


def test_words_are_listed_only_when_asked_for():
    heading = node("heading", "Window manager")
    assert a11y.keep(heading, everything=True, screen=SCREEN, clip=None)
    assert not a11y.keep(node("label", ""), everything=True, screen=SCREEN, clip=None)


def test_a_scoped_walk_keeps_only_what_lies_inside_the_window():
    clip = (0, 51, 1280, 800)
    assert a11y.keep(node("push button", "Back", y=96), everything=False, screen=SCREEN,
                     clip=clip)
    assert not a11y.keep(node("push button", "Mousepad", y=0), everything=False,
                         screen=SCREEN, clip=clip)
    off = node("push button", "x", x=-200, y=900)
    assert not a11y.keep(off, everything=False, screen=SCREEN, clip=None)


def test_a_wrapper_with_its_targets_name_is_listed_once_as_the_target():
    item = node("list item", "Donate", x=1016, y=162, w=51, h=17)
    link = node("link", "Donate", x=1016, y=162, w=51, h=17) | {"depth": 9}
    item["depth"] = 8
    other = node("push button", "Search", x=662, y=154, w=78, h=32)
    assert a11y.dedupe([item, link, other]) == [link, other]


def test_elements_are_numbered_in_reading_order():
    found = a11y.number([node("b", "", x=300, y=14), node("a", "", x=10, y=200),
                         node("c", "", x=20, y=10)])
    assert [(e["n"], e["role"]) for e in found] == [(1, "c"), (2, "b"), (3, "a")]


def test_find_matches_name_or_description_and_an_exact_role():
    el = node("link", "View history") | {"description": "past revisions"}
    assert a11y.matches(el, "history", None)
    assert a11y.matches(el, "REVISIONS", "link")
    assert not a11y.matches(el, "history", "push button")


# ---- the door --------------------------------------------------------------------------------


@pytest.fixture
def ask(tmp_path, monkeypatch):
    """One operation through the agent's own socket: the status and the reply."""
    path = tmp_path / "agent.sock"
    monkeypatch.setattr(desktop, "HOME", tmp_path)
    serving = agent.make_server(path)
    threading.Thread(target=serving.serve_forever, daemon=True).start()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    def post(op: str, body: object = None, method: str = "POST") -> tuple[int, dict]:
        door = http.client.HTTPConnection("desktop", timeout=20)
        door.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        door.sock.connect(str(path))
        door.request(method, f"/{op}", json.dumps(body or {}).encode())
        with door.getresponse() as reply:
            return reply.status, json.loads(reply.read())

    yield post
    serving.shutdown()
    serving.server_close()


def test_files_go_in_and_out_of_the_users_home(ask, tmp_path):
    assert ask("file_put", {"path": "docs/a.txt", "b64": "aGk="})[1]["size"] == 2
    assert (tmp_path / "docs" / "a.txt").read_text() == "hi"
    assert ask("file-get", {"path": "docs/a.txt"})[1]["b64"] == "aGk="
    (tmp_path / "out").symlink_to("/etc")
    for escape in ("../etc/passwd", "/etc/passwd", "out/passwd", ""):
        status, told = ask("file_get", {"path": escape})
        assert status == 400 and ("outside" in told["error"] or "required" in told["error"])


@pytest.mark.parametrize(("op", "body", "named"), [
    ("reboot", {}, "/reboot"), ("input", {"op": "wink"}, "wink|click"), ("input", [1], "object"),
    ("element", {"n": 7}, "no element 7"), ("launch", {"argv": "firefox"}, "argv")])
def test_a_request_the_agent_cannot_serve_is_refused_with_the_reason(ask, op, body, named):
    status, told = ask(op, body)
    assert status == 400 and any(word in told["error"] for word in named.split("|"))


def test_nothing_is_done_on_a_get(ask):
    assert ask("health", method="GET")[0] == 405


def test_an_action_comes_with_the_picture_after_it(ask, monkeypatch):
    ran = []
    monkeypatch.setattr(xctl, "run", lambda argv, **_: ran.append(argv))
    monkeypatch.setattr(xctl, "active_window", lambda: {"title": "Editor"})
    monkeypatch.setattr(desktop.Desktop, "op_shot", lambda _self, req: {"png": "x", "of": req})
    status, told = ask("input", {"op": "key", "keys": ["Return"], "settle": 0, "scale": 0.5})
    assert status == 200 and ran == [xctl.key_argv(["Return"])]
    assert told == {"ok": True, "after": {"png": "x", "of": {"scale": 0.5}}, "active": "Editor"}
    assert "after" not in ask("input", {"op": "key", "keys": ["a"], "shot": False})[1]


def test_the_agent_shows_no_folder(ask):
    """It runs beside the programs a web page may have taken over, and as the same user."""
    for op in ("mount", "unmount", "mounts"):
        status, told = ask(op, {"path": "/srv/a", "name": "a"})
        assert status == 400 and "no such operation" in told["error"], op


def test_the_contract_lists_every_operation():
    text = SCREEN_MD.read_text(encoding="utf-8")
    served = {name[3:] for name in dir(desktop.Desktop) if name.startswith("op_")}
    assert {op for op in served if f"`{op}`" not in text and f"/{op}" not in text} == set()
    assert served >= desktop.ACTING


# ---- readiness ---------------------------------------------------------------------------------


class _ServedError(Exception):
    """The agent went on to answer requests."""


def _main_with(monkeypatch, tmp_path, wmctrl) -> list[str]:
    """Run the agent's `main` with `wmctrl` in place of the program; what happened, in order."""
    happened: list[str] = []

    def run(argv, **_kwargs):
        happened.append(argv[0])
        return wmctrl(len(happened))

    class Server:
        def serve_forever(self) -> None:
            raise _ServedError

    def make_server(_path):
        happened.append("door")
        return Server()

    monkeypatch.setenv("DESKTOP_AGENT_SOCKET", str(tmp_path / "agent.sock"))
    monkeypatch.setattr(xctl, "run", run)
    monkeypatch.setattr(xctl.time, "sleep", lambda _s: None)
    monkeypatch.setattr(agent, "make_server", make_server)
    with pytest.raises(_ServedError):
        agent.main()
    return happened


def test_the_door_opens_only_once_the_windows_can_be_listed(monkeypatch, tmp_path):
    def wmctrl(call):
        if call < 3:
            raise RuntimeError("wmctrl failed (1): Cannot get client list properties.")
        return ""

    assert _main_with(monkeypatch, tmp_path, wmctrl) == ["wmctrl", "wmctrl", "wmctrl", "door"]


def test_a_session_without_a_window_manager_still_gets_its_door(monkeypatch, tmp_path):
    def wmctrl(_call):
        raise RuntimeError("wmctrl failed (1): Cannot get client list properties.")

    monkeypatch.setattr(agent, "MANAGER_WAIT_S", 0.0)
    assert _main_with(monkeypatch, tmp_path, wmctrl)[-1] == "door"
