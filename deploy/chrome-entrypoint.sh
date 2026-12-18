#!/usr/bin/env bash
# Bring up the virtual display, the hands-on VNC path, and Chrome — in that order, because each
# needs the one before it. All five run in the BACKGROUND and this script supervises them with
# `wait -n`: the first one to exit ends the container, and compose's restart policy brings the
# whole sidecar back with the profile intact. Supervising only Chrome (what `exec` did) left any
# other process free to die into a container that is up and broken (SD2.5).
#
# Runs as root only long enough to make the bind-mounted profile writable (Docker creates a
# missing bind root-owned), then drops to `mark` — the same dance the engine entrypoint does.
set -euo pipefail

log() { printf '[chrome] %s\n' "$*" >&2; }

PROFILE="${CHROME_PROFILE:-/home/mark/chrome-profile}"
DISPLAY_NUM="${DISPLAY:-:99}"
GEOMETRY="${SCREEN_GEOMETRY:-1920x1080x24}"
CDP_PORT="${CDP_PORT:-9222}"
CDP_INTERNAL_PORT="${CDP_INTERNAL_PORT:-9223}"
VNC_PORT="${VNC_PORT:-6080}"
VNC_INTERNAL_PORT="${VNC_INTERNAL_PORT:-6081}"

# Both protocols this container speaks authenticate NOTHING of their own, and the engine
# container is one docker network away — so the ports are fronted by a bearer-token proxy and
# the real services listen on loopback only. Refuse to start without the token rather than open
# an unauthenticated door that looks guarded: a browser holding live site sessions is the most
# valuable thing on this host.
if [ -z "${BROWSER_CDP_TOKEN:-}" ]; then
    log "FATAL: BROWSER_CDP_TOKEN is not set. The CDP and noVNC ports have no authentication"
    log "       of their own, so this container will not start an unauthenticated browser."
    log "       Set it in the compose environment (see deploy/DOCKER.md)."
    exit 78    # EX_CONFIG
fi
# "1920x1080x24" (an Xvfb screen spec) -> "1920,1080" (what Chrome's --window-size wants)
WINDOW_SIZE="$(printf '%s' "$GEOMETRY" | cut -d x -f1,2 | tr x ,)"

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$PROFILE"
    chown -R mark:mark "$PROFILE" /home/mark
    log "profile $PROFILE ready; dropping to mark"
    exec gosu mark "$0" "$@"
fi

# A profile copied off a running browser, or left behind by a container that was killed rather
# than stopped, keeps these lock files. Chrome then refuses to use the directory and silently
# opens a throwaway profile instead — which looks exactly like "all my logins are gone".
rm -f "$PROFILE"/Singleton* 2>/dev/null || true

log "starting Xvfb on $DISPLAY_NUM ($GEOMETRY)"
Xvfb "$DISPLAY_NUM" -screen 0 "$GEOMETRY" -nolisten tcp &
XVFB_PID=$!
for _ in $(seq 1 50); do
    xdpyinfo -display "$DISPLAY_NUM" >/dev/null 2>&1 && break
    sleep 0.2
done

# x11vnc listens on loopback only. The way in is the noVNC page below, whose port compose
# publishes to the HOST's loopback — so reaching the browser means an SSH tunnel or a VPN,
# never an open VNC port on the LAN.
log "starting x11vnc (loopback :5900)"
x11vnc -display "$DISPLAY_NUM" -rfbport 5900 -localhost -forever -shared -nopw -quiet &
X11VNC_PID=$!

log "starting noVNC on 127.0.0.1:$VNC_INTERNAL_PORT (fronted by the auth proxy)"
websockify --web=/usr/share/novnc "127.0.0.1:$VNC_INTERNAL_PORT" 127.0.0.1:5900 &
WEBSOCKIFY_PID=$!

# Chrome refuses to bind DevTools anywhere but loopback, so this is how another container reaches
# it — now through the auth proxy rather than a bare socat forward. The proxy keeps the property
# that made the forward work: it listens on the address the client dialled and passes `Host`
# through untouched, so DevTools still accepts the IP literal and echoes it back in the
# websocket URL it hands out. Nothing has to rewrite those URLs.
log "fronting CDP :$CDP_PORT -> 127.0.0.1:$CDP_INTERNAL_PORT and noVNC :$VNC_PORT -> 127.0.0.1:$VNC_INTERNAL_PORT"
python3 /usr/local/bin/browser-auth-proxy.py \
    --map "0.0.0.0:${CDP_PORT}=127.0.0.1:${CDP_INTERNAL_PORT}:cdp" \
    --map "0.0.0.0:${VNC_PORT}=127.0.0.1:${VNC_INTERNAL_PORT}:novnc" &
PROXY_PID=$!

# RENDERER BOUNDS. This container is capped at 2 GiB and the HOST is the binding constraint,
# not the cap — measured with 7 renderers at 123-289 MB each. Chrome's launch line carried no
# renderer bound at all, so the only thing limiting the process count was how many tabs were
# open, and the only thing limiting their size was the container cap the kernel enforces by
# killing something.
#
# --renderer-process-limit bounds HOW MANY: past it Chrome puts further sites into an existing
# renderer instead of forking a new one. Tabs keep working; what is given up is some
# site-per-process isolation between them, which this sidecar already accepts between pages of
# one site. --js-flags=--max-old-space-size bounds how big ONE renderer's JS heap may grow, so
# a runaway page hits a V8 heap error in its own tab rather than the container's OOM killer.
#
# A replacement browser was considered first and measured worse: Lightpanda renders nothing
# graphical and takes no screenshots, Firefox measures about twice Chrome's footprint on the
# same pages, and this sidecar is headful under Xvfb on purpose (see the comment on that flag).
# So the footprint is cut in place.
RENDERER_LIMIT="${CHROME_RENDERER_LIMIT:-6}"
RENDERER_HEAP_MB="${CHROME_RENDERER_HEAP_MB:-256}"

# --password-store=basic: there is no keyring in a container. Left to guess, Chrome picks a
# backend per desktop-environment heuristics and can wrap the cookie key in something that is
# not here, which reads as "logged out" every start. `basic` is deterministic and portable —
# it is also what makes a profile seeded from another machine openable at all.
# The window is sized to the whole framebuffer so the noVNC view is a full browser rather than a
# small window on a large black desktop — there is no window manager here to maximize it.
# dbus-launch gives Chrome the session bus it expects; without one every start buries the real
# log lines under a screenful of "Failed to connect to the bus".
log "starting Chrome (headful under Xvfb, DevTools on 127.0.0.1:$CDP_INTERNAL_PORT)"
dbus-launch --exit-with-session google-chrome-stable \
    --user-data-dir="$PROFILE" \
    --remote-debugging-port="$CDP_INTERNAL_PORT" \
    --remote-allow-origins=* \
    --password-store=basic \
    --window-position=0,0 \
    --window-size="$WINDOW_SIZE" \
    --renderer-process-limit="$RENDERER_LIMIT" \
    --js-flags="--max-old-space-size=$RENDERER_HEAP_MB" \
    --disable-gpu \
    --disable-dev-shm-usage \
    --no-first-run \
    --no-default-browser-check \
    "$@" &
CHROME_PID=$!

# FIVE processes, one container, and the container must die whole or not at all. Chrome used to
# run in the FOREGROUND under `exec`, so compose's `restart:` only ever saw the BROWSER die; any
# of the others dying left a container that is up and broken — Xvfb gone means Chrome paints into
# nothing, websockify gone means the noVNC page never connects, the auth proxy gone means every
# CDP client is refused — and nothing exited, so nothing restarted. The symptom that reaches a
# person is "the browser view is black" with a healthy-looking container behind it (SD2.5).
#
# So wait for the FIRST of them to exit, say which it was, and leave. This script is PID 1 (the
# root->mark `exec gosu` above re-execs it), so exiting here stops the container and `restart:`
# brings the whole sidecar back together, profile intact. `wait -n` returns the child's own
# status, which `set -e` would otherwise make fatal before anything is logged.
status=0
died=""
wait -n -p died || status=$?
case "${died:-}" in
    "$CHROME_PID")     what="Chrome" ;;
    "$XVFB_PID")       what="Xvfb (the virtual display)" ;;
    "$X11VNC_PID")     what="x11vnc" ;;
    "$WEBSOCKIFY_PID") what="websockify (the noVNC bridge)" ;;
    "$PROXY_PID")      what="the CDP/noVNC auth proxy" ;;
    *)                 what="an unnamed child (pid ${died:-unknown})" ;;
esac
log "$what exited with status $status — ending the container so restart: brings the whole sidecar back"
exit "$status"
