# The screen's own door

What a user of the machine finds of its screen, from the inside. `../PROTOCOL.md` is the contract
between broker and guest; this file is the one between the guest and the `desktop` util.

A command of the user finds two sockets: the screen's agent, and the supervisor's door for showing
folders. The agent runs on the screen, beside whatever a web page may have taken over there, and with
the same uid; so it is not asked for anything that a program on the screen must not have.

## The agent's socket: `/run/user/<uid>/desktop-agent.sock`

It exists while the user's screen is open, is mode 0600 and belongs to the user: **who can open it
is who the caller is**. A missing socket means that this user has no screen open right now.

HTTP/1.1 over that socket: `POST /<operation>` with a JSON object as the body and a
`Content-Length`. Every answer is JSON; 400 and 500 carry `{"error": str}`. One request at a time.

| Operation | Body → answer |
|---|---|
| `health` `shot` `zoom` `tree` `find` `input` `element` `windows` `window` `clipboard` `launch` `file_get` `file_put` | as `agent/desktop.py` defines them |

## The supervisor's door: `/run/screen-door.sock`

Only a user's commands find it. The screen's programs do not: one of them could ask for every folder
of the run. The peer's uid says whose screen it is about. One JSON line each way and connection; a
refusal is `{"error": {"code": "refused", "message": str}}`.

| Request | Answer |
|---|---|
| `{"op": "show", "path": str, "rw": bool, "name": str}` | `{"ok": true, "name", "path", "rw", "guest_path"}`; an empty `name` means the folder's own |
| `{"op": "hide", "name": str}` | `{"ok": true, "shares": [{"name", "path", "rw", "guest_path"}]}`: what is left |
| `{"op": "shown"}` | `{"ok": true, "shares": […]}` |

The screen's programs see the user's home and nothing of the run's folders. `show` gives them one
folder of those the machine holds for this user, at `~/mnt/<name>`; `path` is the folder's
ordinary absolute path. A folder outside the run's own, or a path through a symbolic link, is
refused with the reason. `rw` can only narrow what the run may do, never widen it. What is mounted
goes when the screen closes.

## What a command cannot reach

The X display, the VNC socket and the session bus of the screen are not in a command's `/tmp` and
`/run`, and a program on the screen sees no command's processes. The home directory is shared.
