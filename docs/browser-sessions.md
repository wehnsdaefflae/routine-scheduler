# Browser sessions — the shared signed-in Chrome

Some sources are only readable while signed in, and offer no API and no token: the session is a
cookie jar inside a browser. The `chrome` compose service is that browser. It is one long-lived
headful Chrome; a person signs in **once** on its screen, and every later run inherits the session.

It is a service of its own, so the engine image stays engine-only and the daemon supervises no
second process. A computer for ONE routine, with none of these sessions in it, is a different thing:
see [desktop sessions](desktop-sessions.md).

## How a routine gets it

1. **Grant the `browser-sessions` permission.** Its `requires:` reserves the `browser-session` util,
   so the browser is reachable only by a routine it was deliberately given to. Its prose carries the
   conduct: work in a tab of your own, never type a password or a login code, and act as the
   operator only with approval of that act.
2. **Grant the `BROWSER_CDP_TOKEN` secret.** Both ports of the browser refuse a caller without it
   (below), and the engine injects it only into a util that declares it
   ([sandboxing](sandboxing.md)).

The `browser-session` util is part of the instance's util library, not of the seed. Its verbs for
the shared browser:

| verb | effect |
|---|---|
| `attach` | opens a tab of the caller's own in the shared browser; `--cdp` defaults to that browser |
| `do` | acts in that tab only: navigate, click, type, read a value, take a screenshot |
| `status` | the state of the caller's session |
| `stop` | closes only the tab the session created, never the browser |

A tab is identified by its CDP target id, so routines attached at once do not touch each other's
tabs or the operator's. A library util may also drive this browser itself: the `job` util reads
signed-in job boards this way.

## The endpoint and its bearer door

| port | protocol | address on the `browser` network |
|---|---|---|
| 9222 | Chrome DevTools (CDP) | `http://172.30.7.10:9222` |
| 6080 | the screen, noVNC | `http://172.30.7.10:6080` |

DevTools and VNC authenticate nothing themselves, and whoever reaches either drives live sessions.
`deploy/browser-auth-proxy.py` therefore listens on both ports and passes a connection on only when
its request head carries `Authorization: Bearer <BROWSER_CDP_TOKEN>`. It fails closed: without a
token it refuses everything, and compose and the entrypoint refuse to start the service.

The token has two homes that must hold the same value: `.env`, which the container reads, and the
Secrets store, which the engine and the console read.

Three properties of the address are deliberate:

- **It is a pinned IP, not a service name.** DevTools refuses a `Host` header that is a name. The
  address is set in `docker-compose.yml`; a change there must also be made here and in the util.
- **It is on a network of its own**, not on the engine's: a browser sharing the engine's network
  namespace would lose its network at every engine restart. Neither container depends on the
  other's uptime.
- **The proxy listens on the port the client dials.** Chrome hands out WebSocket URLs built from the
  `Host` it was called with, so they point at the proxy again and nothing is rewritten.

## The profile

Every login lands in the Chrome profile, a bind mount at `~/chrome-profile` on the host. It is
carried by the backup and is as sensitive as the passwords behind it.

A profile copied from a desktop machine does **not** carry its logins. Desktop Chrome encrypts
cookies with a key held in that machine's keyring (values prefixed `v11`, or an `encrypted_key` in
`Local State`), and without that key they are unreadable. This Chrome runs with
`--password-store=basic`, so its own profile moves between hosts intact. Sign in again on the screen
instead of importing a profile.

## Signing in

Set the server setting `browser_view_url` (Settings → Server) to the noVNC page,
`http://172.30.7.10:6080/vnc.html`. The console then shows the screen in two places; while the
setting is blank it shows neither.

- **The Browser page (`#/browser`)** is interactive: sign in to each site there, choosing "stay
  signed in" where offered. The profile is written as you go.
- **The browser dock**, bottom right on every page, is a read-only view of the same screen. It rests
  open only on a wide window, connects when it is first open and visible, and hangs up while
  `#/browser` is shown. Its title opens the full screen in a new tab.

Several viewers can be connected at once. The clipboard is noVNC's own panel, behind the handle at
the screen's left edge: text put there goes to the browser, and what the browser copies appears
there.

### How the console carries the screen

Both views load from the console's own origin, `/browser-view/…`, relayed by
`src/rsched/web/screens/relay.py`. An https page may not open an insecure `ws://`, and the relay
needs no second certificate or hostname. It is one implementation for every screen: a row in
`SCREENS` (`src/rsched/web/screens/screen.py`) names the mount point, the config field, the secret
for the upstream door and the cookie.

An `<iframe>` cannot send a bearer header, so the console first asks for a pass
(`POST /api/browser-view/pass`): an HttpOnly, `SameSite=Strict` cookie scoped to that path and valid
for 12 hours. A pass for one screen opens no other. A run cannot obtain one, because its API token
is refused the mutation and every relay path.

**The console is the only way in for a person.** Compose also publishes the screen on the host's
loopback (`127.0.0.1:${RSCHED_VNC_PORT:-6080}`), but the bearer door stands there too, and a plain
browser cannot send the header. Never publish either port wider: it is a keyboard and a mouse on the
operator's accounts.

## Operating it

- **Memory is the limit.** The entrypoint bounds the renderer processes
  (`CHROME_RENDERER_LIMIT`, 6) and the heap of each (`CHROME_RENDERER_HEAP_MB`, 256), so a runaway
  page fails in its own tab. Close tabs after a login.
- **If any process of the container ends, the container ends**, and `restart: unless-stopped` brings
  all of it back with the profile intact.
- **Logins that all vanish at once** usually mean a stale `Singleton*` lock: Chrome then opens a
  throwaway profile. The entrypoint clears the locks at every start, so restart the service.
- **After an image rebuild**, run `docker compose up -d --force-recreate chrome`.
- **Chrome's own renderer sandbox stays on.** The service relaxes seccomp for it, because this is
  the process that renders untrusted pages.

To see whether the endpoint answers, run this on the host; it reads the token inside the container:

```bash
docker exec rsched-chrome sh -c \
  'curl -s -H "Authorization: Bearer $BROWSER_CDP_TOKEN" http://172.30.7.10:9222/json/version'
```

A JSON body naming the Chrome build means the HTTP endpoint answers. It does not prove that CDP can
attach: a wedged browser serves this page while every attach hangs. `docker compose restart chrome`
clears that.

Whether one site is still *signed in* only a read of that site shows. The `job` util, for example,
reports a `logged_out` flag rather than an empty list.

The browser test suite attaches to this same Chrome ([testing](testing.md)), so it competes for
memory with any routine using the browser at that moment.
