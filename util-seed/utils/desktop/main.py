# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""desktop — work at this routine's own SCREEN in the machine, the way a person would.

usage: gu desktop status
       gu desktop shot [--marks] [--grid [STEP]] [--scope active|all|APP] [--all] [--out PNG]
       gu desktop zoom X Y [--radius PX] [--factor N] [--out PNG]
       gu desktop tree [--scope active|all|APP] [--all] [--json]
       gu desktop find TEXT [--role ROLE] [--scope …]
       gu desktop click (X Y | --el N) [--button left|middle|right] [--double] [--mods ctrl,shift]
       gu desktop move X Y | drag X1 Y1 X2 Y2 [--mods …] | scroll X Y [--dy N] [--dx N]
       gu desktop type TEXT [--paste] | key CHORD [CHORD …] [--hold | --release]
       gu desktop act N [--action NAME] | set-text N TEXT | read N | focus N
       gu desktop windows | window OP (--id ID | --title TEXT) [--x --y --w --h] | workspace N
       gu desktop clipboard [--set TEXT] | launch [--out PNG] [--] CMD [ARG …]
       gu desktop put LOCAL REMOTE | get REMOTE LOCAL
       gu desktop mount FOLDER [--rw] [--name NAME] | unmount NAME | mounts
       gu desktop --selftest
calls: (none)
tags: desktop, gui, vm, computer-use, screenshot, accessibility
net: none
fs: roots

The screen is a Debian + XFCE session on an X11 server in the instance's virtual machine, under
this routine's own Linux user, so every mouse, keyboard and window operation a person can make is
available, and every GTK/Qt/Firefox widget is NAMED in the accessibility tree with its screen box.
It is open while the run is working and closes when the run ends, or stops to wait for a person:
every program ends then. What was saved in the desktop's home folder stays for the next run, so
save before you finish. The operator can watch the screen and take it over.

FOLDERS: `mount FOLDER` shows one of the run's granted folders live to the screen's programs, at
~/mnt/<name> (read-only; --rw to let them write it). They see no other folder of the run. A
routine's own root cannot be mounted read-write — mount a subfolder such as artifacts/.

FINDING WHAT TO CLICK — in this order:
  1. `find TEXT` / `tree`: elements by role and name, each with a NUMBER. Then `click --el N`,
     or `act N` (the widget's own action, no coordinates at all). Exact, no vision needed.
  2. `shot --marks`: the screenshot with every listed element boxed and numbered — look at it
     and answer with a number.
  3. Only for things the tree cannot name (a canvas, an image, a game): `shot --grid`, read a
     coordinate off the ruler, then `zoom X Y` around it — a close-up with a fine grid in SCREEN
     coordinates and a crosshair on X,Y — and correct once before you click.
Numbers are valid until the next listing (tree, find, shot --marks) replaces them.

Every acting command (click, move, drag, scroll, type, key, act, set-text, focus, window,
workspace, launch) waits for the screen to settle and saves the screenshot AFTER it to
state/desktop-view.png (--out to change, --no-shot to skip) — look at it with your image-viewing
action to see what the action did. put / get copy single files to and from the desktop's home.

It runs in the machine, as the routine's user, and talks to that user's desktop agent on a Unix
socket only that user can open: the uid says who is calling, so there is no token and nothing to
declare. Folders are shown by the machine itself, at a door the screen's programs cannot reach. Every request fits inside the call's deadline (RSCHED_UTIL_TIMEOUT_S).
--selftest is offline: it serves a fake agent on a Unix socket and drives every command at it."""
from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import socket
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

#: Names another agent socket than the user's own (`agent_socket`); the tests serve one.
SOCKET_VAR = "DESKTOP_AGENT_SOCKET"
#: Names another door than `DOOR`; the tests serve one.
DOOR_VAR = "DESKTOP_DOOR"
#: Where the machine is asked to show a folder on the screen, by commands and by nothing on it.
DOOR = "/run/screen-door.sock"
VIEW = "state/desktop-view.png"
ZOOM_VIEW = "state/desktop-zoom.png"
REQUEST_TIMEOUT_S = 90
#: Left between a request's timeout and the call's own deadline, to report the failure in.
REPORT_MARGIN_S = 5
#: The most elements one listing prints.
LEGEND_MAX = 200

#: Ends a failure that leaves open whether the operation was done.
MAYBE_DONE = "It may still have been carried out: look at the screen before repeating it."

#: One of the agent's JSON answers.
Reply = dict[str, Any]


class Failure(Exception):
    """Something the caller is told in one line, with exit status 2."""


# ---- transport ---------------------------------------------------------------------------

def _timeout() -> float:
    """One request's timeout, inside the deadline the scheduler gave this call."""
    budget = os.environ.get("RSCHED_UTIL_TIMEOUT_S", "")
    if budget.replace(".", "", 1).isdigit():
        return max(5.0, min(REQUEST_TIMEOUT_S, float(budget) - REPORT_MARGIN_S))
    return REQUEST_TIMEOUT_S


def agent_socket() -> str:
    """Where this user's desktop agent listens. The directory is the user's alone, so which
    screen a caller reaches follows from its uid and from nothing it says."""
    return os.environ.get(SOCKET_VAR) or f"/run/user/{os.getuid()}/desktop-agent.sock"


class _AgentConnection(http.client.HTTPConnection):
    """HTTP to the desktop agent over its Unix socket."""

    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def _error_text(body: bytes) -> str:
    """The agent's own words for why it answered with an error status."""
    text = body.decode("utf-8", "replace").strip()
    try:
        return str(json.loads(text)["error"])
    except (ValueError, KeyError, TypeError):
        return text


def _no_screen(path: str, exc: OSError) -> Failure:
    return Failure(f"no screen is open for this user ({path}: {exc.strerror}). A screen opens with "
                   "the run of a routine that has the `desktop-sessions` permission; no command "
                   "here starts one. From a `shell` command, call this util as a `util` action "
                   "instead; otherwise carry on with work that needs no screen.")


def folders(op: str, **request: object) -> Reply:
    """One request about the folders shown on this user's screen, at the machine's door."""
    path, timeout = os.environ.get(DOOR_VAR) or DOOR, _timeout()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as door:
        door.settimeout(timeout)
        try:
            door.connect(path)
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            raise _no_screen(path, exc) from None
        except OSError as exc:
            raise Failure(f"the machine cannot be asked about folders ({path}: "
                          f"{exc.strerror or exc}); nothing was changed.") from None
        try:
            door.sendall(json.dumps({"op": op, **request}).encode() + b"\n")
            with door.makefile("rb") as answer:
                reply: Reply = json.loads(answer.readline())
        except TimeoutError:
            raise Failure(f"the machine gave no answer about folders within {timeout:g} s; "
                          "`mounts` says what is shown now.") from None
        except (OSError, ValueError) as exc:
            raise Failure(f"the machine broke off while it was asked about folders ({exc}); "
                          "`mounts` says what is shown now.") from None
    if "error" in reply:
        raise Failure(str(reply["error"]["message"]))
    return reply


def call(op: str, payload: dict[str, Any] | None = None) -> Reply:
    """POST one operation to this user's desktop agent and return its JSON reply. A failure says
    whether the operation can have happened: an acting one must not be repeated blindly."""
    path, timeout = agent_socket(), _timeout()
    agent = _AgentConnection(path, timeout)
    try:
        try:
            agent.connect()
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            raise _no_screen(path, exc) from None
        except BlockingIOError:         # more callers wait at the agent's door than it holds
            raise Failure(f"the screen is busy with other commands; /{op} was not carried out. "
                          "Try it again.") from None
        except OSError as exc:
            raise Failure(f"the screen cannot be reached ({path}: {exc.strerror or exc}); /{op} "
                          "was not carried out.") from None
        try:
            agent.request("POST", f"/{op}", body=json.dumps(payload or {}).encode(),
                          headers={"Content-Type": "application/json"})
            answer = agent.getresponse()
            status, body = answer.status, answer.read()
        except TimeoutError:
            raise Failure(f"/{op} got no answer within {timeout:g} s. {MAYBE_DONE}") from None
        except (OSError, http.client.HTTPException) as exc:
            raise Failure(f"the screen went away during /{op} ({exc or type(exc).__name__}). "
                          f"{MAYBE_DONE}") from None
    finally:
        agent.close()
    if status != http.client.OK:
        # a 4xx is a refusal; a 5xx broke somewhere, perhaps after the action
        doubt = f". {MAYBE_DONE}" if status >= http.client.INTERNAL_SERVER_ERROR else ""
        raise Failure(f"desktop /{op} failed ({status}): {_error_text(body)}{doubt}")
    reply: Reply = json.loads(body or b"{}")
    return reply


# ---- rendering -----------------------------------------------------------------------------

def compact(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def save(b64: str, out: str) -> Path:
    """Write a reply's bytes to `out`; returns the path. The reply is there, so what was asked of
    the desktop is done: a failed write must not read as an action to repeat."""
    path = Path(out)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(b64))
    except OSError as exc:
        raise Failure(f"the desktop did what was asked, but its answer cannot be written to "
                      f"{path}: {exc.strerror or exc}. Name a place this run may write.") from None
    return path


def legend_line(el: dict[str, Any]) -> str:
    """One element: its number, role, name, box, state and actions."""
    flags = [f for f in ("focused", "checked") if el.get(f)]
    if el.get("enabled") is False:
        flags.append("disabled")
    tail = f" [{', '.join(flags)}]" if flags else ""
    acts = f" actions: {', '.join(el['actions'])}" if el.get("actions") else ""
    return (f"[{el['n']}] {el['role']} {compact(el.get('name', ''))} "
            f"@{el['x']},{el['y']} {el['w']}x{el['h']}{tail}{acts}")


def legend(elements: list[dict[str, Any]], truncated: bool | None = None) -> str:
    """A numbered listing, saying when it is cut, partial or empty."""
    lines = [legend_line(e) for e in elements[:LEGEND_MAX]]
    if len(elements) > LEGEND_MAX:
        lines.append(f"… {len(elements) - LEGEND_MAX} more — narrow with `find` or --scope")
    if truncated:
        lines.append("(the walk hit its node/time budget — this list is PARTIAL; scope it down)")
    if not elements:
        lines.append("(no elements — the window may not expose an accessibility tree; use a "
                     "shot with --grid and zoom instead)")
    return "\n".join(lines)


# ---- commands that look or carry -----------------------------------------------------------

def cmd_status(_args: argparse.Namespace) -> str:
    r = call("health")
    width, height = r["screen"]
    active = f", active: {compact(r['active'])}" if r.get("active") else ""
    return f"screen open: {width}x{height}, {r['windows']} window(s){active}"


def cmd_mount(args: argparse.Namespace) -> str:
    """Ask for a folder to be shown to the screen's programs. The machine decides, by the run's
    own folders; what this run cannot list, or write with --rw, is answered here: the machine
    repeats the mode it was asked for, also where every write would fail."""
    folder = (Path.cwd() / Path(args.folder).expanduser()).resolve()
    try:
        with os.scandir(folder):
            pass
    except PermissionError:
        raise Failure(f"this run may not read {folder}, so it cannot mount it") from None
    except OSError:
        raise Failure(f"{folder} is not a folder this run can see") from None
    if args.rw:
        try:
            with tempfile.TemporaryFile(dir=folder):
                pass
        except OSError as exc:
            raise Failure(f"cannot write into {folder} ({exc.strerror}) — this run may not write "
                          "there, so it cannot mount it read-write") from None
    r = folders("show", path=str(folder), rw=args.rw, name=args.name or "")
    return (f"mounted {r['path']} at {r['guest_path']} in the desktop "
            f"({'read-write' if r['rw'] else 'read-only'})")


def _share_listing(reply: Reply) -> str:
    return "\n".join(f"{m['name']}: {m['path']} -> {m['guest_path']} "
                     f"({'rw' if m['rw'] else 'ro'})"
                     for m in reply["shares"]) or "(no folders mounted)"


def cmd_unmount(args: argparse.Namespace) -> str:
    return f"unmounted {args.name}\n" + _share_listing(folders("hide", name=args.name))


def cmd_mounts(_args: argparse.Namespace) -> str:
    return _share_listing(folders("shown"))


def cmd_shot(args: argparse.Namespace) -> str:
    r = call("shot", {"marks": args.marks, "grid": args.grid or 0, "scope": args.scope,
                      "all": args.all, "scale": args.scale})
    head = f"screenshot: {save(r['png'], args.out or VIEW)} ({r['size'][0]}x{r['size'][1]})"
    if args.marks:
        return head + "\n" + legend(r.get("elements", []), r.get("truncated"))
    return head


def cmd_zoom(args: argparse.Namespace) -> str:
    r = call("zoom", {"x": args.x, "y": args.y, "radius": args.radius, "factor": args.factor})
    x0, y0, x1, y1 = r["box"]
    return (f"zoom: {save(r['png'], args.out or ZOOM_VIEW)} — screen box ({x0},{y0})-"
            f"({x1},{y1}) at {r['factor']}x; grid labels and the crosshair ({args.x},"
            f"{args.y}) are SCREEN coordinates")


def _element_listing(reply: Reply, as_json: bool) -> str:
    if as_json:
        return compact(reply)
    return legend(reply.get("elements", []), reply.get("truncated"))


def cmd_tree(args: argparse.Namespace) -> str:
    return _element_listing(call("tree", {"scope": args.scope, "all": args.all}), args.json)


def cmd_find(args: argparse.Namespace) -> str:
    return _element_listing(call("find", {"scope": args.scope, "all": False, "text": args.text,
                                          "role": args.role}), args.json)


def cmd_windows(args: argparse.Namespace) -> str:
    r = call("windows")
    if args.json:
        return compact(r)
    return "\n".join(
        f"{'*' if w['active'] else ' '} {w['id']} ws{w['desktop']} @{w['x']},{w['y']} "
        f"{w['w']}x{w['h']} {compact(w['title'])}"
        for w in r["windows"]) or "(no windows)"


def cmd_clipboard(args: argparse.Namespace) -> str:
    if args.set is None:
        return str(call("clipboard")["text"])
    call("clipboard", {"text": args.set})
    return "clipboard set"


def cmd_get(args: argparse.Namespace) -> str:
    r = call("file_get", {"path": args.remote})
    dest = save(r["b64"], args.local)
    return f"copied {r['path']} -> {dest} ({dest.stat().st_size} bytes)"


def cmd_put(args: argparse.Namespace) -> str:
    src = Path(args.local)
    if not src.is_file():
        raise Failure(f"{src} is not a file")
    r = call("file_put", {"path": args.remote,
                          "b64": base64.b64encode(src.read_bytes()).decode("ascii")})
    return f"copied {src} -> {r['path']} ({r['size']} bytes)"


def cmd_read(args: argparse.Namespace) -> str:
    """An element's text. It takes the acting commands' flags and no screenshot."""
    return str(call("element", {"n": args.n, "op": "read", "shot": False,
                                "settle": args.settle}).get("text", ""))


# ---- commands that act ---------------------------------------------------------------------
#
# Each returns the desktop's reply and what it did; `acted` turns the two into the answer.

#: A command that acts: `(the reply, what was done)`.
Action = Callable[[argparse.Namespace], tuple[Reply, str]]


def acted(action: Action) -> Callable[[argparse.Namespace], str]:
    """`action` as a command: its answer names the screenshot taken after it and the window
    that is active now."""
    def command(args: argparse.Namespace) -> str:
        reply, what = action(args)
        parts = []
        after = reply.get("after")
        if after and not args.no_shot:
            w, h = after.get("size", ["?", "?"])
            parts.append(f"view: {save(after['png'], args.out or VIEW)} ({w}x{h})")
        if reply.get("active") is not None:
            parts.append(f"active window: {compact(reply['active'])}")
        return f"ok — {what}" + (f"; {'; '.join(parts)}" if parts else "")
    return command


def _act(op: str, args: argparse.Namespace, payload: dict[str, Any]) -> Reply:
    """Send an acting operation with the caller's wishes about the screenshot after it."""
    return call(op, {**payload, "shot": not args.no_shot, "settle": args.settle})


def _mods(raw: str | None) -> list[str]:
    return [m.strip() for m in (raw or "").split(",") if m.strip()]


def click(args: argparse.Namespace) -> tuple[Reply, str]:
    press = {"op": "click", "button": args.button, "count": 2 if args.double else args.count,
             "mods": _mods(args.mods)}
    if args.el is not None:
        r = _act("element", args, {"n": args.el, **press})
        return r, f"clicked element {args.el} at {tuple(r['clicked'])}"
    if args.x is None or args.y is None:
        raise Failure("click needs X Y, or --el N from the latest listing")
    return (_act("input", args, {"x": args.x, "y": args.y, **press}),
            f"clicked ({args.x},{args.y})")


def move(args: argparse.Namespace) -> tuple[Reply, str]:
    return (_act("input", args, {"op": "move", "x": args.x, "y": args.y}),
            f"pointer at ({args.x},{args.y})")


def drag(args: argparse.Namespace) -> tuple[Reply, str]:
    return (_act("input", args, {"op": "drag", "x": args.x1, "y": args.y1, "x2": args.x2,
                                 "y2": args.y2, "button": args.button,
                                 "mods": _mods(args.mods)}),
            f"dragged ({args.x1},{args.y1}) -> ({args.x2},{args.y2})")


def scroll(args: argparse.Namespace) -> tuple[Reply, str]:
    return (_act("input", args, {"op": "scroll", "x": args.x, "y": args.y, "dy": args.dy,
                                 "dx": args.dx}),
            f"scrolled dy={args.dy} dx={args.dx} at ({args.x},{args.y})")


def type_text(args: argparse.Namespace) -> tuple[Reply, str]:
    return (_act("input", args, {"op": "paste" if args.paste else "type", "text": args.text}),
            f"{'pasted' if args.paste else 'typed'} {len(args.text)} character(s)")


def key(args: argparse.Namespace) -> tuple[Reply, str]:
    op = "keydown" if args.hold else "keyup" if args.release else "key"
    return _act("input", args, {"op": op, "keys": args.chords}), f"{op} {' '.join(args.chords)}"


def _on_element(args: argparse.Namespace, op: str, **extra: object) -> tuple[Reply, str]:
    r = _act("element", args, {"n": args.n, "op": op, **extra})
    return r, f"{args.cmd} element {args.n}" + (f" ({r['action']})" if r.get("action") else "")


def act(args: argparse.Namespace) -> tuple[Reply, str]:
    return _on_element(args, "action", name=args.action)


def set_text(args: argparse.Namespace) -> tuple[Reply, str]:
    return _on_element(args, "set_text", text=args.text)


def focus(args: argparse.Namespace) -> tuple[Reply, str]:
    return _on_element(args, "focus")


def window(args: argparse.Namespace) -> tuple[Reply, str]:
    r = _act("window", args, {"op": args.op, "id": args.id, "title": args.title, "x": args.x,
                              "y": args.y, "w": args.w, "h": args.h})
    return r, f"window {args.op} {r.get('id')}"


def workspace(args: argparse.Namespace) -> tuple[Reply, str]:
    return (_act("window", args, {"op": "workspace", "index": args.index}),
            f"switched to workspace {args.index}")


def launch(args: argparse.Namespace) -> tuple[Reply, str]:
    r = _act("launch", args, {"argv": args.argv})
    opened = f"window {compact(r['window'])}" if r.get("window") else "no new window within 10 s"
    return r, f"launched {args.argv[0]} (pid {r['pid']}, {opened})"


# ---- cli -----------------------------------------------------------------------------------

BUTTONS = ("left", "middle", "right")
WINDOW_OPS = ("focus", "close", "minimize", "maximize", "unmaximize", "fullscreen", "move",
              "resize", "geometry")


#: Adds a command by name and handler; returns its parser, to be given its flags.
Adder = Callable[[str, Callable[[argparse.Namespace], Any]], argparse.ArgumentParser]


def parser() -> argparse.ArgumentParser:
    """Every command: its flags, and in `run` the function that answers it."""
    ap = argparse.ArgumentParser(prog="gu desktop",
                                 description=(__doc__ or "").split("\n\n", maxsplit=1)[0])
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")

    def plain(name: str, run: Callable[[argparse.Namespace], str]) -> argparse.ArgumentParser:
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        return p

    def acting(name: str, action: Action) -> argparse.ArgumentParser:
        return _shot_flags(plain(name, acted(action)))

    _session_commands(plain)
    _look_commands(plain)
    _input_commands(acting)
    _element_commands(plain, acting)
    _window_commands(plain, acting)
    _program_and_file_commands(plain, acting)
    return ap


def _shot_flags(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
    p.add_argument("--out", help=f"where the after-screenshot goes (default {VIEW})")
    p.add_argument("--no-shot", action="store_true", help="skip the after-screenshot")
    p.add_argument("--settle", type=float, default=0.4, help="seconds to wait before it")
    return p


def _scoped(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
    p.add_argument("--scope", default="active",
                   help="active (focused window + popups + panel), all, or an app name")
    return p


def _session_commands(plain: Adder) -> None:
    plain("status", cmd_status)
    p = plain("mount", cmd_mount)
    p.add_argument("folder")
    p.add_argument("--rw", action="store_true", help="let desktop apps write it")
    p.add_argument("--name", help="the folder's name under ~/mnt (default: its own)")
    plain("unmount", cmd_unmount).add_argument("name")
    plain("mounts", cmd_mounts)


def _look_commands(plain: Adder) -> None:
    p = _scoped(plain("shot", cmd_shot))
    p.add_argument("--marks", action="store_true", help="box and number every listed element")
    p.add_argument("--grid", type=int, nargs="?", const=100, help="ruler every STEP px")
    p.add_argument("--all", action="store_true", help="also list labels and other text")
    p.add_argument("--scale", type=float, default=1.0)
    p.add_argument("--out")
    p = plain("zoom", cmd_zoom)
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.add_argument("--radius", type=int, default=100)
    p.add_argument("--factor", type=int, default=3)
    p.add_argument("--out")
    p = _scoped(plain("tree", cmd_tree))
    p.add_argument("--all", action="store_true")
    p.add_argument("--json", action="store_true")
    p = _scoped(plain("find", cmd_find))
    p.add_argument("text")
    p.add_argument("--role")
    p.add_argument("--json", action="store_true")


def _input_commands(acting: Adder) -> None:
    p = acting("click", click)
    p.add_argument("x", type=int, nargs="?")
    p.add_argument("y", type=int, nargs="?")
    p.add_argument("--el", type=int, help="an element number from the latest listing")
    p.add_argument("--button", default="left", choices=BUTTONS)
    p.add_argument("--double", action="store_true")
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--mods", help="modifiers held during the click, e.g. ctrl,shift")
    p = acting("move", move)
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p = acting("drag", drag)
    for name in ("x1", "y1", "x2", "y2"):
        p.add_argument(name, type=int)
    p.add_argument("--button", default="left", choices=BUTTONS)
    p.add_argument("--mods")
    p = acting("scroll", scroll)
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.add_argument("--dy", type=int, default=3, help="wheel clicks; positive scrolls DOWN")
    p.add_argument("--dx", type=int, default=0, help="wheel clicks; positive scrolls RIGHT")
    p = acting("type", type_text)
    p.add_argument("text")
    p.add_argument("--paste", action="store_true", help="via the clipboard (any script/emoji)")
    p = acting("key", key)
    p.add_argument("chords", nargs="+", help="e.g. ctrl+s, Return, alt+F4, ctrl+shift+t")
    hold = p.add_mutually_exclusive_group()
    hold.add_argument("--hold", action="store_true", help="press and keep held")
    hold.add_argument("--release", action="store_true", help="release a held key")


def _element_commands(plain: Adder, acting: Adder) -> None:
    p = acting("act", act)
    p.add_argument("n", type=int)
    p.add_argument("--action", help="which of its actions (default: its first)")
    _shot_flags(plain("read", cmd_read)).add_argument("n", type=int)
    acting("focus", focus).add_argument("n", type=int)
    p = acting("set-text", set_text)
    p.add_argument("n", type=int)
    p.add_argument("text")


def _window_commands(plain: Adder, acting: Adder) -> None:
    plain("windows", cmd_windows).add_argument("--json", action="store_true")
    p = acting("window", window)
    p.add_argument("op", choices=WINDOW_OPS)
    p.add_argument("--id")
    p.add_argument("--title")
    for name in ("x", "y", "w", "h"):
        p.add_argument(f"--{name}", type=int)
    acting("workspace", workspace).add_argument("index", type=int)


def _program_and_file_commands(plain: Adder, acting: Adder) -> None:
    plain("clipboard", cmd_clipboard).add_argument("--set")
    acting("launch", launch).add_argument("argv", nargs=argparse.REMAINDER)
    p = plain("put", cmd_put)
    p.add_argument("local")
    p.add_argument("remote")
    p = plain("get", cmd_get)
    p.add_argument("remote")
    p.add_argument("local")


def main(argv: list[str] | None = None) -> int:
    ap = parser()
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.cmd:
        ap.print_help()
        return 2
    if args.cmd == "launch":
        # REMAINDER keeps a `--` separator; it is the caller's, not part of the command.
        args.argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
        if not args.argv:
            print("launch needs a command", file=sys.stderr)
            return 2
    try:
        print(args.run(args))
    except Failure as exc:
        print(f"desktop: {exc}", file=sys.stderr)
        return 2
    return 0


# ---- selftest ------------------------------------------------------------------------------

# A 1x1 PNG: enough to prove a screenshot is decoded and written where it was asked to go.
PIXEL = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAA"
         "AABJRU5ErkJggg==")


def _fake_replies() -> dict[str, Reply]:
    """What the fake desktop answers, by operation."""
    element = {"n": 1, "role": "push button", "name": "Save", "x": 10, "y": 20, "w": 80, "h": 24,
               "actions": ["click"], "focused": True}
    after = {"png": PIXEL, "size": [1280, 800]}
    share = {"name": "data", "path": "/x/data", "rw": False,
             "guest_path": "/home/operator/mnt/data"}
    return {
        "health": {"ok": True, "screen": [1280, 800], "display": ":1", "active": "Mousepad",
                   "windows": 2},
        "show": {"ok": True, **share},
        "shown": {"ok": True, "shares": [share]},
        "hide": {"ok": True, "shares": []},
        "shot": {"png": PIXEL, "size": [1280, 800], "elements": [element], "truncated": False},
        "zoom": {"png": PIXEL, "box": [540, 300, 740, 500], "factor": 3},
        "tree": {"elements": [element], "truncated": True},
        "find": {"elements": [], "truncated": False},
        "input": {"ok": True, "after": after, "active": "Mousepad"},
        "element": {"ok": True, "clicked": [50, 32], "after": after, "active": "Mousepad",
                    "text": "hello"},
        "windows": {"windows": [{"id": "0x01", "desktop": 0, "pid": 1, "x": 0, "y": 0,
                                 "w": 640, "h": 480, "title": "Mousepad", "active": True}]},
        "file_get": {"b64": base64.b64encode(b"data").decode(), "path": "/home/operator/a.txt"},
        "file_put": {"ok": True, "path": "/home/operator/b.txt", "size": 4},
        "clipboard": {"text": "clip"},
        "launch": {"ok": True, "pid": 42, "window": "Firefox", "after": after,
                   "active": "Firefox"},
    }


class _FakeDesktop:
    """A desktop agent on a Unix socket at `path`, and the machine's door for folders at `door`.
    It records what either was asked and by which uid, and runs commands against itself."""

    def __init__(self, path: str, door: str) -> None:
        # the server stack loads only here: every other call is a client
        import struct  # noqa: PLC0415
        import threading  # noqa: PLC0415
        from http.server import BaseHTTPRequestHandler  # noqa: PLC0415
        from socketserver import StreamRequestHandler, UnixStreamServer  # noqa: PLC0415

        self.path = path
        self.seen: list[tuple[str, dict[str, Any]]] = []
        self.callers: list[int] = []
        self.refusal = ""               # the agent's reason, when it is to turn requests down
        self.refusal_status = 400
        fake, replies = self, _fake_replies()

        def note_caller(connection: socket.socket) -> None:
            peer = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            fake.callers.append(struct.unpack("3i", peer)[1])

        class Folders(StreamRequestHandler):
            def handle(self) -> None:
                note_caller(self.connection)
                request = json.loads(self.rfile.readline())
                op = request.pop("op")
                fake.seen.append((op, request))
                reply = ({"error": {"code": "refused", "message": fake.refusal}} if fake.refusal
                         else replies[op])
                self.wfile.write(json.dumps(reply).encode() + b"\n")

        class Agent(BaseHTTPRequestHandler):
            def log_message(self, *_a: object) -> None:
                pass

            def do_POST(self) -> None:
                op = self.path.strip("/")
                note_caller(self.connection)
                fake.seen.append(
                    (op, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                data = json.dumps({"error": fake.refusal} if fake.refusal
                                  else replies[op]).encode()
                self.send_response(fake.refusal_status if fake.refusal else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.servers = [UnixStreamServer(path, Agent), UnixStreamServer(door, Folders)]
        for server in self.servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()

    @property
    def last(self) -> dict[str, Any]:
        """The payload of the latest request."""
        return self.seen[-1][1]

    def run(self, *argv: str) -> tuple[int, str]:
        """One command line against this desktop: `(exit code, stdout and stderr)`."""
        import contextlib  # noqa: PLC0415 — selftest only, like the server stack
        import io  # noqa: PLC0415

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = main(list(argv))
        return code, buf.getvalue()

    def close(self) -> None:
        for server in self.servers:
            server.shutdown()
            server.server_close()


def _check_desktop_and_folders(fake: _FakeDesktop) -> None:
    code, text = fake.run("status")
    assert code == 0 and text.strip() == (
        'screen open: 1280x800, 2 window(s), active: "Mousepad"'), text
    assert fake.callers == [os.getuid()], fake.callers
    folder = Path("folder")
    folder.mkdir()
    code, text = fake.run("mount", "folder")
    assert code == 0 and "read-only" in text, text
    assert fake.last == {"path": str(folder.resolve()), "rw": False, "name": ""}, fake.last
    fake.run("mount", "folder", "--rw", "--name", "work")
    assert fake.last["rw"] is True and fake.last["name"] == "work", fake.last
    assert not list(folder.iterdir()), "a mount left something in the folder"
    code, text = fake.run("mount", "missing")
    assert code == 2 and "not a folder this run can see" in text, text
    code, text = fake.run("mounts")
    assert "data: /x/data -> /home/operator/mnt/data (ro)" in text, text
    code, text = fake.run("unmount", "data")
    assert "unmounted data" in text and "(no folders mounted)" in text, text
    fake.refusal = "/x is not one of this run's folders"
    code, text = fake.run("mount", "folder")
    assert code == 2 and text.strip() == f"desktop: {fake.refusal}", text
    fake.refusal = ""


def _check_looking(fake: _FakeDesktop) -> None:
    code, text = fake.run("shot", "--marks")
    assert code == 0 and '[1] push button "Save" @10,20 80x24 [focused] actions: click' in text
    assert Path(VIEW).read_bytes().startswith(b"\x89PNG"), "the screenshot was not written"
    assert fake.seen[-1] == ("shot", {"marks": True, "grid": 0, "scope": "active", "all": False,
                                      "scale": 1.0}), fake.seen[-1]
    code, text = fake.run("zoom", "640", "400")
    assert code == 0 and "(540,300)-(740,500) at 3x" in text and Path(ZOOM_VIEW).is_file()
    code, text = fake.run("tree")
    assert "PARTIAL" in text, text
    code, text = fake.run("find", "Nope")
    assert "no elements" in text, text
    code, text = fake.run("read", "1")
    assert text.strip() == "hello" and fake.last["shot"] is False, text
    code, text = fake.run("windows")
    assert "* 0x01 ws0" in text, text


def _check_acting(fake: _FakeDesktop) -> None:
    code, text = fake.run("click", "--el", "1", "--double", "--mods", "ctrl")
    assert code == 0 and "clicked element 1 at (50, 32)" in text and "view:" in text, text
    assert fake.last["count"] == 2 and fake.last["mods"] == ["ctrl"], fake.last
    code, text = fake.run("click", "5", "6", "--no-shot")
    assert code == 0 and "view:" not in text and fake.last["shot"] is False, text
    code, text = fake.run("click")
    assert code == 2 and "needs X Y" in text, text
    fake.run("drag", "1", "2", "3", "4")
    assert fake.last | {"op": "drag", "x": 1, "y": 2, "x2": 3, "y2": 4} == fake.last
    fake.run("key", "ctrl+s", "Return")
    assert fake.last["keys"] == ["ctrl+s", "Return"] and fake.last["op"] == "key"
    fake.run("key", "shift", "--hold")
    assert fake.last["op"] == "keydown"
    code, text = fake.run("type", "héllo", "--paste")
    assert fake.last["op"] == "paste" and "pasted 5" in text, text
    fake.run("act", "1", "--action", "click")
    assert fake.last | {"op": "action", "name": "click"} == fake.last
    fake.run("window", "maximize", "--title", "Mouse")
    assert fake.last["op"] == "maximize" and fake.last["title"] == "Mouse"
    code, text = fake.run("launch", "--", "firefox-esr", "--new-window")
    assert fake.last["argv"] == ["firefox-esr", "--new-window"], fake.last
    assert '(pid 42, window "Firefox")' in text, text


def _check_carrying(fake: _FakeDesktop) -> None:
    Path("in.txt").write_text("data")
    code, text = fake.run("put", "in.txt", "b.txt")
    assert code == 0 and base64.b64decode(fake.last["b64"]) == b"data", text
    fake.run("get", "a.txt", "sub/a.txt")
    assert Path("sub/a.txt").read_bytes() == b"data"
    code, text = fake.run("clipboard")
    assert text.strip() == "clip"


def _check_failures(fake: _FakeDesktop) -> None:
    """The agent's refusal in its own words, a short deadline, and a screen that is not open."""
    fake.refusal = "no such window: 'x'"
    code, text = fake.run("window", "focus", "--title", "x")
    assert code == 2 and "/window failed (400): no such window: 'x'" in text, text
    assert MAYBE_DONE not in text, text
    fake.refusal_status = 500
    code, text = fake.run("window", "focus", "--title", "x")
    assert code == 2 and "/window failed (500)" in text and MAYBE_DONE in text, text
    os.environ["RSCHED_UTIL_TIMEOUT_S"] = "12"
    assert _timeout() == 7.0
    del os.environ["RSCHED_UTIL_TIMEOUT_S"]
    fake.close()
    code, text = fake.run("windows")
    assert code == 2 and "no screen is open" in text, text
    code, text = fake.run("mounts")
    assert code == 2 and "no screen is open" in text, text


def selftest() -> int:
    """Drive every kind of command at the fake, offline, in a throwaway working directory."""
    home = Path.cwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        try:
            # a relative name: a socket's whole path may be 107 bytes at most
            fake = _FakeDesktop("agent.sock", "door.sock")
            os.environ[SOCKET_VAR], os.environ[DOOR_VAR] = "agent.sock", "door.sock"
            for check in (_check_desktop_and_folders, _check_looking, _check_acting,
                          _check_carrying, _check_failures):
                check(fake)
        finally:
            os.chdir(home)
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
