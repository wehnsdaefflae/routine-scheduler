#!/usr/bin/env sh
# Runs as root: Docker creates any MISSING bind-mount as root:root, which the non-root runtime user
# then can't write (a fresh deploy couldn't even generate its config/token). Make the mount points
# writable by `mark`, then drop privileges and start the daemon.
#
# The list is every WRITABLE bind of docker-compose.yml's rsched service that Docker would create
# (tests/deploy/test_deploy_state.py holds it to that file: it once stopped at the homes that existed
# when it was written, so conversations, background tasks, the messenger session stores and the
# `claude /login` store all arrived root-owned and unusable on a fresh host), then two XDG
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
  "/home/mark/.cache/uv" ; do
  mkdir -p "$d"
  chown mark:mark "$d" 2>/dev/null || true
done
# ~/.cache/uv needs a RECURSIVE repair, not just its top dir: uv creates per-script
# environments under it at every util call, and anything that runs uv in this container as
# root (a `docker exec` without -u, which is what root-by-default gives you) leaves
# environments-v2/ — or a wheels-v6/ entry — owned by root INSIDE an otherwise mark-owned
# tree. The uid-1000 daemon then fails to create its env and EVERY util call in the instance
# dies with "failed to create directory .../environments-v2/...: Permission denied", for every
# routine at once (2026-08-26; same class as the F97 ~/.local/state bug above and the
# util-stats root:root one). Only the offenders are touched, so this stays cheap on a warm
# cache.
find /home/mark/.cache/uv ! -user mark -exec chown mark:mark {} + 2>/dev/null || true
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

exec gosu mark "$@"
