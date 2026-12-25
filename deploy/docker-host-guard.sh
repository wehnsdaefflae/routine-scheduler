#!/usr/bin/env bash
# Refuse a compose command whose Docker daemon is not on the host that holds this checkout.
#
# A compose command reaches whatever daemon the calling shell sees, and nothing ties that to the
# checkout a script reads its files from. Run inside a network mount of another host's checkout, a
# script would rewrite that host's `.env` and then start a second fleet on this one, bound to
# whatever this machine holds at the same paths. Two signals catch it, and either is a refusal:
#   * the checkout is on a network filesystem, so its files belong to another machine;
#   * `docker info`'s Name, the daemon's own host name, is not this host's — a remote DOCKER_HOST or
#     a desktop VM.
#
# Usage, from a script in this directory:
#     . "<this directory>/docker-host-guard.sh"
#     require_local_docker_host            # before the FIRST docker command, and before any
#                                          # write that a wrong-host run would misdirect
# A read-only report calls it too: about the wrong daemon, it lists an empty fleet as a healthy one.

# The checkout this script belongs to (not $PWD: a caller may cd anywhere).
_guard_checkout() { cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd; }

# "" when the checkout is on a local filesystem, else the network filesystem's type.
_guard_network_fs() {
  local fs
  fs=$(findmnt -T "$(_guard_checkout)" -no FSTYPE 2>/dev/null) || return 0
  case "$fs" in
    fuse.sshfs | sshfs | nfs | nfs4 | cifs | smb3 | fuse.rclone | afs) printf '%s' "$fs" ;;
  esac
}

# Refuse unless the Docker daemon runs on the host holding this checkout. Prints what it
# compared, so a refusal is diagnosable without re-running the two commands by hand.
require_local_docker_host() {
  local checkout netfs daemon here
  checkout=$(_guard_checkout)

  # The checkout first: it needs no daemon, and it says whose files are about to be rewritten.
  netfs=$(_guard_network_fs)
  if [ -n "$netfs" ]; then
    cat >&2 <<EOF
refusing: this checkout is on a $netfs mount, so it belongs to another host.
  checkout: $checkout
Compose would resolve every bind path in docker-compose.yml on THIS machine, against files that
live on the other one, and a write to .env would change the other host's configuration.
Run the command on the host that owns the checkout, e.g.
  ssh <that host> 'cd <the real checkout path> && $(basename -- "$0") ${1:-<args>}'
EOF
    return 1
  fi

  # An unreachable daemon is refused as well: every later docker command would fail the same way.
  if ! daemon=$(docker info --format '{{.Name}}' 2>/dev/null) || [ -z "$daemon" ]; then
    echo "refusing: no Docker daemon answered \`docker info\` (is it running? is DOCKER_HOST set to a host that is down?)" >&2
    return 1
  fi
  here=$(hostname)
  if [ "$daemon" != "$here" ]; then
    cat >&2 <<EOF
refusing: the Docker daemon is not on this host.
  docker info Name: $daemon
  hostname:         $here
  DOCKER_HOST:      ${DOCKER_HOST:-(unset)}
  checkout:         $checkout
Compose would build images, create networks and start containers on '$daemon' from files that
live here — a second fleet on the wrong machine, bound to whatever that machine has at these
paths. Run the command on '$daemon' itself, or unset DOCKER_HOST so it reaches this host's
daemon.
EOF
    return 1
  fi
  return 0
}
