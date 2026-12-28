#!/usr/bin/env bash
# Start the machine's container: the broker's root helper, the broker as the instance's user, and
# the door to the screens. PROTOCOL.md says what they serve. The helper makes the guest's network
# links, their firewall and the DNS forwarder, and it stays the only root process that acts on a
# request.
#
# The container ends when the helper or the broker ends: a helper that was started again alone would
# have forgotten what it had mounted. Docker's restart policy then starts both.
set -euo pipefail

log() { printf '[machine] %s\n' "$*" >&2; }
refuse() { log "FATAL: $1"; shift; for line in "$@"; do log "       $line"; done; exit 78; }  # EX_CONFIG

PROFILE=rsched-machine
LIB=/usr/local/lib/rsched-machine
VNC_PORT=6080
VNC_INTERNAL_PORT=6081
user="$(cat /etc/rsched-user)"     # the account the engine's image was built with

# Docker refuses to start the container when the host has not loaded the profile named in compose. What
# it does not notice is a compose file that names another, or none.
attr=/proc/self/attr/apparmor/current
[ -e "$attr" ] || attr=/proc/self/attr/current      # a kernel without stacked security modules
confined="$(tr -d '\0\n' < "$attr" 2>/dev/null || true)"
if [ "$confined" != "$PROFILE (enforce)" ]; then
    refuse "this container must run under the AppArmor profile $PROFILE, and runs under: ${confined:-none}" \
        "On the HOST, from the checkout's root:" \
        "  sudo install -m 0644 deploy/machine/apparmor/$PROFILE /etc/apparmor.d/" \
        "  sudo apparmor_parser -r /etc/apparmor.d/$PROFILE" \
        "and compose must say \`security_opt: apparmor=$PROFILE\` (deploy/DOCKER.md, 'The machine')."
fi
for device in /dev/kvm /dev/net/tun; do
    [ -c "$device" ] || refuse "$device is not available in this container." \
        "The machine is a KVM guest: the host needs hardware virtualisation, and compose must" \
        "pass the device through."
done
image_home="$(getent passwd "$user" | cut -d: -f6)"
if [ "$HOME" != "$image_home" ]; then
    refuse "this image was built for the home $image_home, but compose mounts under $HOME" \
        "(RSCHED_CONTAINER_HOME in .env). Rebuild it: docker compose build"
fi

STATE="${MACHINE_STATE:-$HOME/machine}"
CONTROL="${MACHINE_CONTROL:-$HOME/.local/share/rsched-vm/machine}"
# Docker makes a missing bind root's, and every directory above a mount point too.
for dir in "$STATE" "$CONTROL" "$HOME/.cache"; do
    mkdir -p "$dir"
    chown "$user:" "$dir"
done
chmod 0700 "$STATE" "$CONTROL"

# /dev/kvm keeps the HOST's group id, which names nothing in this image.
kvm_gid="$(stat -c %g /dev/kvm)"
kvm_group="$(getent group "$kvm_gid" | cut -d: -f1 || true)"
if [ -z "$kvm_group" ]; then
    kvm_group=kvmhost
    groupadd -g "$kvm_gid" "$kvm_group"
fi
usermod -aG "$kvm_group" "$user"
# The broker keeps this container's copy of the engine's Python environment up to date. In the engine's
# own container the account never gets this group: there a run could change what the daemon executes.
usermod -aG rsched-venv "$user"

cd /
as_user() {
    exec gosu "$user" "$@"
}

env PYTHONPATH="$LIB" python3 -s -P -m machine.broker helper &
helper=$!
as_user env PYTHONPATH="$LIB" python3 -s -P -m machine.broker serve &
broker=$!

# A person's way to a screen, for the console's relay alone. noVNC picks the screen by the random name of
# its socket, and the proxy before it asks for the broker's key. Neither holds anything of the
# machine, so each is started again when it ends.
screens() {
    while true; do
        gosu "$user" websockify --web=/usr/share/novnc --token-plugin UnixDomainSocketDirectory \
            --token-source "$STATE/run/screens" "127.0.0.1:$VNC_INTERNAL_PORT" >/dev/null || true
        sleep 2
    done
}
door() {
    until [ -s "$CONTROL/key" ]; do sleep 0.5; done
    while true; do
        MACHINE_KEY="$(cat "$CONTROL/key")" gosu "$user" python3 -s -P \
            /usr/local/bin/browser-auth-proxy.py --token-env MACHINE_KEY \
            --map "0.0.0.0:$VNC_PORT=127.0.0.1:$VNC_INTERNAL_PORT:screens" || true
        sleep 2
    done
}
screens &
door &

# A stop is the broker's to carry out: it suspends the machine or shuts it down, and needs the helper
# for that until it is done.
trap 'kill -TERM "$broker" 2>/dev/null || true' TERM INT
code=0
wait -n "$helper" "$broker" || code=$?
kill -TERM "$broker" 2>/dev/null || true
while kill -0 "$broker" 2>/dev/null; do
    code=0
    wait "$broker" || code=$?
done
log "the broker or its root helper ended (code $code); the container ends"
exit "$code"
