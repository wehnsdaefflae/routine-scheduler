#!/usr/bin/env bash
# One user's X session: Xvnc (an X server that IS a VNC server — no GPU, no display device) and
# XFCE inside a D-Bus session of its own, with the control agent in it, because the agent needs the
# session's accessibility bus. Started by the supervisor (screens.py) as the user. When XFCE ends (a
# log-out from its menu, a crash), the whole of it starts again: the screen is open until the
# supervisor closes it.
#
# Every way in is a Unix socket: a program on another user's screen shares this network link, and
# neither X nor VNC would tell the two users apart.
set -euo pipefail
umask 077

mkdir -p "$HOME/.cache"
exec > "$HOME/.cache/machine-screen.log" 2>&1

# A new home gets the skeleton (XFCE's panel layout, so the desktop does not open on a question). The
# marker is written last: a copy that was cut short is done again.
if [ ! -e "$HOME/.desktop-initialized" ]; then
    cp -r /etc/skel/. "$HOME/"
    touch "$HOME/.desktop-initialized"
fi

export DISPLAY=:1 XAUTHORITY="$XDG_RUNTIME_DIR/Xauthority"
: > "$XAUTHORITY"
xauth -q add "$DISPLAY" . "$(mcookie)"
here="$(dirname "$0")"

while true; do
    rm -f /tmp/.X1-lock /tmp/.X11-unix/X1
    # The picture has no password: only the supervisor reaches the folder this socket lies in.
    Xvnc "$DISPLAY" -geometry "${DESKTOP_GEOMETRY:-1280x800}" -depth 24 -auth "$XAUTHORITY" \
        -SecurityTypes None -rfbport -1 -rfbunixpath "$DESKTOP_VNC_SOCKET" -rfbunixmode 0600 \
        -AlwaysShared -AcceptSetDesktopSize=0 -nolisten tcp -nolisten local -desktop "rsched" &
    server=$!
    for _ in $(seq 1 100); do
        [ -S /tmp/.X11-unix/X1 ] && break
        sleep 0.1
    done
    xset s off -dpms s noblank || true
    dbus-run-session -- "$here/inner.sh" || true
    kill "$server" 2>/dev/null || true
    wait "$server" || true
    sleep 2
done
