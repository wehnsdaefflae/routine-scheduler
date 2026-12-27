#!/usr/bin/env sh
# Runs as root: Docker creates any MISSING bind-mount as root:root, which the non-root runtime user
# then can't write (a fresh deploy couldn't even generate its config/token). Make the mount points
# writable by that user, then drop privileges and start the daemon.
#
# The list is every WRITABLE bind of docker-compose.yml's rsched service that Docker would create
# (tests/deploy/test_deploy_state.py holds it to that file), then the XDG directories that are not
# binds at all.
set -e
user="$(cat /etc/rsched-user)"     # the account this image was built with (Dockerfile)
# `gosu` takes the runtime user's home from /etc/passwd, compose sets HOME: with two different homes
# the daemon would start empty beside the mounted data and lose what it writes on the next recreate.
image_home="$(getent passwd "$user" | cut -d: -f6)"
if [ "$HOME" != "$image_home" ]; then
  echo "FATAL: this image was built for the home $image_home, but compose mounts under $HOME" >&2
  echo "       (RSCHED_CONTAINER_HOME in .env). Rebuild it: docker compose build" >&2
  exit 78    # EX_CONFIG
fi
# Compose hands the account to the build alone, so the instance's choice is read where compose reads
# it. Without a line there, nothing is configured that the image could contradict.
wanted="$(sed -n "s/^RSCHED_CONTAINER_USER=[\"']\{0,1\}\([A-Za-z0-9_.-]*\).*/\1/p" \
  "$HOME/git-repos/routine-scheduler/.env" 2>/dev/null | tail -n 1)"
if [ -n "$wanted" ] && [ "$wanted" != "$user" ]; then
  echo "FATAL: this image was built for the account $user, but the instance configures $wanted" >&2
  echo "       (RSCHED_CONTAINER_USER in .env). Rebuild it: docker compose build" >&2
  exit 78
fi
for d in \
  "$HOME/git-repos/routine-scheduler" \
  "$HOME/.config/routine-scheduler" \
  "$HOME/.config/gh" \
  "$HOME/routines" \
  "$HOME/conversations" \
  "$HOME/background" \
  "$HOME/.claude" \
  "$HOME/telegram-sessions" \
  "$HOME/signal-sessions" \
  "$HOME/whatsapp-sessions" \
  "$HOME/.local/share/routine-scheduler-libraries" \
  "$HOME/.cache/ms-playwright" \
  "$HOME/.local/state" \
  "$HOME/.local/share/rsched-vm" \
  "$HOME/.cache" \
  "$HOME/.cache/rsched-uv" ; do
  mkdir -p "$d"
  chown "$user:" "$d" 2>/dev/null || true
done
# The jails' uv cache needs a RECURSIVE repair, not just its top dir: uv creates per-script
# environments under it at every util call, and a util run in this container as root (a `docker exec`
# without -u) leaves some of them root-owned, after which every util call of the instance fails to
# create its own. Only the offenders are touched, so this stays cheap on a warm cache.
find "$HOME/.cache/rsched-uv" ! -user "$user" -exec chown "$user:" {} + 2>/dev/null || true
# ~/.local/state above is no bind, but Docker creates ~/.local as root for the library's bind under
# ~/.local/share, and the daemon could then make no state directory of its own (the util-stats
# snapshot is one).
# /dev/kvm, when this host maps it into the container (its docker-compose.override.yml — see
# deploy/DOCKER.md, "KVM for runs"), keeps the HOST's group id, which names nothing in this image,
# so a bare device map leaves it unopenable by the run user: give the gid a name and that user the group,
# exactly as deploy/desktop-entrypoint.sh does for the desktops. gosu takes a user's groups from
# /etc/group, so the daemon and every run it spawns can open the device. No device, nothing done.
if [ -c /dev/kvm ]; then
  kvm_gid="$(stat -c %g /dev/kvm)"
  kvm_group="$(getent group "$kvm_gid" | cut -d: -f1 || true)"
  if [ -z "$kvm_group" ]; then
    kvm_group=kvmhost
    groupadd -g "$kvm_gid" "$kvm_group"
  fi
  usermod -aG "$kvm_group" "$user"
fi
# The micro-VM guests' network links (deploy/microvm/net-setup.sh): taps owned by the run user, NAT
# and a DNS forwarder, made here because only root holds NET_ADMIN. Without the tun device or
# the capability nothing is made, and every selected call says why it ran in the jail instead.
if [ -c /dev/net/tun ] && [ -f /opt/rsched-vm/src/net-setup.sh ]; then
  sh /opt/rsched-vm/src/net-setup.sh \
    || echo "rsched-vm: guest links not made — selected util calls fall back to the jail" >&2
fi
# The gh device-flow token (mounted ~/.config/gh) is useless to git without the credential helper:
# every in-container push would fail "could not read Username" while the host's pushes work.
gosu "$user" sh -c 'command -v gh >/dev/null && gh auth status >/dev/null 2>&1 && gh auth setup-git 2>/dev/null' || true

# The scheduler's environment, brought to the checkout's lockfile: the editable install on a first
# start, and any dependency change committed since. Not as root, because it builds the package from a
# checkout runs may edit; not as the run user, whose files every run may write (Dockerfile). TMPDIR is the
# user's own because /tmp is the host's, where another user's lock file would be in the way.
if [ "$1" = rsched ]; then
  gosu rsched-venv env HOME=/var/cache/rsched-uv UV_CACHE_DIR=/var/cache/rsched-uv \
    TMPDIR=/var/cache/rsched-uv uv sync --frozen --inexact
fi
export VIRTUAL_ENV=/opt/rsched-venv PATH="/opt/rsched-venv/bin:$PATH"

exec gosu "$user" "$@"
