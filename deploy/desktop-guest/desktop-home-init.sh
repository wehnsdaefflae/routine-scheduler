#!/usr/bin/env bash
# First boot of a fresh home disk: give it the skeleton (XFCE's panel layout, so the desktop
# does not open on the "first start of the panel" question). The home disk persists across
# container restarts and image upgrades, so the marker is written last: a copy cut short is redone.
set -euo pipefail
user="$(cat /etc/rsched-user)"
HOME_DIR="$(getent passwd "$user" | cut -d: -f6)"
if [ ! -e "$HOME_DIR/.desktop-initialized" ]; then
    cp -a /etc/skel/. "$HOME_DIR"/
    chown -R "$user:" "$HOME_DIR"
    touch "$HOME_DIR/.desktop-initialized"
fi
