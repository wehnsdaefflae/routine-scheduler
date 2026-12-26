#!/usr/bin/env sh
# Runs as root: Docker creates any MISSING bind-mount as root:root, which the non-root runtime user
# then can't write (a fresh deploy couldn't even generate its config/token). Make the mount points
# writable by `mark`, then drop privileges and start the daemon.
#
# The list is every WRITABLE bind of docker-compose.yml's rsched service that Docker would create
# (tests/deploy/test_deploy_state.py holds it to that file: it once stopped at the homes that existed
# when it was written, so conversations, background tasks, the messenger session stores and the
# `claude /login` store all arrived root-owned and unusable on a fresh host), then the XDG
# directories that are not binds at all (see below).
set -e
for d in \
  "/home/mark/git-repos/routine-scheduler" \
  "/home/mark/.config/routine-scheduler" \
  "/home/mark/.config/gh" \
  "/home/mark/routines" \
  "/home/mark/conversations" \
  "/home/mark/background" \
  "/home/mark/.claude" \
  "/home/mark/telegram-sessions" \
  "/home/mark/signal-sessions" \
  "/home/mark/whatsapp-sessions" \
  "/home/mark/.local/share/routine-scheduler-libraries" \
  "/home/mark/.cache/ms-playwright" \
  "/home/mark/.local/state" \
  "/home/mark/.local/share/rsched-vm" \
  "/home/mark/.cache" \
  "/home/mark/.cache/rsched-uv" ; do
  mkdir -p "$d"
  chown mark:mark "$d" 2>/dev/null || true
done
# The jails' uv cache needs a RECURSIVE repair, not just its top dir: uv creates per-script
# environments under it at every util call, and a util run in this container as root (a `docker exec`
# without -u) leaves some of them root-owned, after which every util call of the instance fails to
# create its own. Only the offenders are touched, so this stays cheap on a warm cache.
find /home/mark/.cache/rsched-uv ! -user mark -exec chown mark:mark {} + 2>/dev/null || true
# NOTE ~/.local/state above: the util-stats snapshot (util_calls.snapshot_path(), the Stats
# tab + `util-stats` util's single source of truth) is written to ~/.local/state/routine-
# scheduler/. That dir is NOT a bind mount, so Docker created ONLY the sibling bind parent
# ~/.local/share as root — leaving ~/.local and ~/.local/state root-owned, so the uid-1000
# daemon's mkdir of ~/.local/state/routine-scheduler failed with PermissionError, silently,
# for four releases (F97). Chowning the XDG state ROOT to mark lets the daemon create any
# state subdir it needs, now and for future consumers.
# The gh device-flow token (mounted ~/.config/gh) is useless to git without the credential
# helper glue — without it, every in-container push fails "could not read Username" while
# host pushes work, and self-audit's commits strand locally.
# /dev/kvm, when this host maps it into the container (its docker-compose.override.yml — see
# deploy/DOCKER.md, "KVM for runs"), keeps the HOST's group id, which names nothing in this image,
# so a bare device map leaves it unopenable by `mark`: give the gid a name and `mark` the group,
# exactly as deploy/desktop-entrypoint.sh does for the desktops. gosu takes `mark`'s groups from
# /etc/group, so the daemon and every run it spawns can open the device. D170 phase 1 (D301(b)):
# the micro-VM measurement needs a run that can. No device, nothing done.
if [ -c /dev/kvm ]; then
  kvm_gid="$(stat -c %g /dev/kvm)"
  kvm_group="$(getent group "$kvm_gid" | cut -d: -f1 || true)"
  if [ -z "$kvm_group" ]; then
    kvm_group=kvmhost
    groupadd -g "$kvm_gid" "$kvm_group"
  fi
  usermod -aG "$kvm_group" mark
fi
# The micro-VM guests' network links (deploy/microvm/net-setup.sh): taps owned by `mark`, NAT
# and a DNS forwarder, made here because only root holds NET_ADMIN. Without the tun device or
# the capability nothing is made, and every selected call says why it ran in the jail instead.
if [ -c /dev/net/tun ] && [ -f /opt/rsched-vm/src/net-setup.sh ]; then
  sh /opt/rsched-vm/src/net-setup.sh \
    || echo "rsched-vm: guest links not made — selected util calls fall back to the jail" >&2
fi
gosu mark sh -c 'command -v gh >/dev/null && gh auth status >/dev/null 2>&1 && gh auth setup-git 2>/dev/null' || true

# The scheduler's environment, brought to the checkout's lockfile: the editable install on a first
# start, and any dependency change committed since. Not as root, because it builds the package from a
# checkout runs may edit; not as `mark`, whose files every run may write (Dockerfile). TMPDIR is the
# user's own because /tmp is the host's, where another user's lock file would be in the way.
if [ "$1" = rsched ]; then
  gosu rsched-venv env HOME=/var/cache/rsched-uv UV_CACHE_DIR=/var/cache/rsched-uv \
    TMPDIR=/var/cache/rsched-uv uv sync --frozen --inexact
fi
export VIRTUAL_ENV=/opt/rsched-venv PATH="/opt/rsched-venv/bin:$PATH"

exec gosu mark "$@"
