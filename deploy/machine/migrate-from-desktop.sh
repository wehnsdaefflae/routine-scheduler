#!/usr/bin/env bash
# migrate-from-desktop.sh — the host's one-time move from the `desktop` service to the machine.
#
# Run it from the checkout you are about to start, as the user that owns RSCHED_HOME, with sudo
# available. It does what deploy/DOCKER.md § "From the desktop container" describes, in order,
# and nothing else: it never merges, never pushes, and never touches a routine's files. No run is
# cut off: scheduling is drained before the first container stops and resumed once the new one is up.
#
#   ./deploy/machine/migrate-from-desktop.sh            # say what would happen, change nothing
#   ./deploy/machine/migrate-from-desktop.sh --apply    # do it
#   ./deploy/machine/migrate-from-desktop.sh --apply --skip-build   # leave the build to you
#
# Every step is idempotent: a step already done is reported as done and skipped, so re-running
# after a failure is safe. `.env` and docker-compose.override.yml are copied to
# <name>.pre-machine.<timestamp> before they are edited.
set -euo pipefail

APPLY=0
SKIP_BUILD=0
for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    --skip-build) SKIP_BUILD=1 ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown argument: $arg" >&2; sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
done

step=0
say()  { printf '\n\033[1m[%d] %s\033[0m\n' "$((++step))" "$1"; }
ok()   { printf '    ok      %s\n' "$1"; }
skip() { printf '    already %s\n' "$1"; }
plan() { printf '    WOULD   %s\n' "$1"; }
die()  { printf '\n\033[31mstopped: %s\033[0m\n' "$1" >&2; exit 1; }
# What a step did, said only when it did it: a dry run has said WOULD already.
did()  { [ "$APPLY" = 0 ] || ok "$1"; }
run()  { if [ "$APPLY" = 1 ]; then "$@"; else plan "$*"; fi; }

cd "$(dirname "$0")/../.."
REPO="$PWD"
[ -f deploy/machine/entrypoint.sh ] || die "$REPO is not a checkout that carries the machine"
[ -f .env ] || die "no .env in $REPO"
STAMP="$(date +%Y%m%d-%H%M%S)"
[ "$APPLY" = 1 ] || printf '\n\033[33mDRY RUN\033[0m — nothing is changed. Add --apply to do it.\n'

# ---------------------------------------------------------------- 0. can this host run it
say "Checking the host"
KVM="${RSCHED_KVM_DEVICE:-/dev/kvm}"         # another in the tests
[ -e "$KVM" ] || die "no $KVM — this host cannot run the machine"
[ -r "$KVM" ] && [ -w "$KVM" ] || printf '    note    /dev/kvm is not writable by you; the container uses its own gid\n'
ok "/dev/kvm is present"
command -v docker >/dev/null || die "docker is not on PATH"
docker compose version >/dev/null 2>&1 || die 'this docker has no "compose" subcommand'
ok "docker compose $(docker compose version --short 2>/dev/null || echo '(version unknown)')"
command -v apparmor_parser >/dev/null || die "apparmor_parser is missing — the container will not start without the profile"
ok "apparmor_parser is present"
DATA="$(sed -n 's/^RSCHED_HOME=//p' .env | tail -1)"; DATA="${DATA:-$HOME}"
ok "RSCHED_HOME = $DATA"
# About 20 GB for the image and the running system, plus room to breathe. Set
# RSCHED_MACHINE_MIN_FREE_GB if the image store lives on another filesystem than RSCHED_HOME.
NEED_GB="${RSCHED_MACHINE_MIN_FREE_GB:-25}"
free_gb="$(df -BG --output=avail "$DATA" | tail -1 | tr -dc '0-9')"
[ "${free_gb:-0}" -ge "$NEED_GB" ] || die "only ${free_gb}G free under $DATA; the image and the running system need about 20G (set RSCHED_MACHINE_MIN_FREE_GB to override)"
ok "${free_gb}G free under $DATA (needs ${NEED_GB}G)"
if [ "$APPLY" = 1 ]; then
  # Asked for now: a password refused later would leave the old container gone and no new one.
  sudo -v || die "sudo is needed to load the AppArmor profile; nothing was changed"
  ok "sudo is available"
fi

# ---------------------------------------------------------------- the scheduler goes quiet
HOLDER=machine-migration
rsched() { docker exec -u "$(id -u):$(id -g)" rsched /opt/rsched-venv/bin/rsched "$@"; }
drained=0
left_paused() {
  [ "$drained" = 1 ] || return 0
  printf '\n\033[31mscheduling is still PAUSED\033[0m. Run this script again, or lift the pause:\n' >&2
  printf '  docker exec -u %s rsched /opt/rsched-venv/bin/rsched drain --resume --holder %s\n' \
    "$(id -u):$(id -g)" "$HOLDER" >&2
}
trap left_paused EXIT
say "Pausing scheduling and waiting for the runs in flight"
if ! docker ps --format '{{.Names}}' | grep -qx rsched; then
  skip "quiet: the engine's container is not running"
elif [ "$APPLY" = 1 ]; then
  drained=1
  rsched drain --holder "$HOLDER" || die "runs are still working; nothing was changed"
  ok "no run is working, and none starts until this is done"
else
  plan "rsched drain --holder $HOLDER"
fi

# ---------------------------------------------------------------- 1. close the old container
say "Stopping the desktop container (closes every home disk cleanly)"
if docker ps -a --format '{{.Names}}' | grep -qx rsched-desktop; then
  run docker stop -t 45 rsched-desktop
  run docker rm rsched-desktop
  did "rsched-desktop stopped and removed"
else
  skip "no rsched-desktop container"
fi

# ---------------------------------------------------------------- 2. the home disks
say "Handing the home disks to the machine"
run mkdir -p "$DATA/machine/homes"
run chmod 700 "$DATA/machine" "$DATA/machine/homes"
moved=0
if [ -d "$DATA/desktop-vm/homes" ]; then
  shopt -s nullglob
  for img in "$DATA"/desktop-vm/homes/routines--*.img "$DATA"/desktop-vm/homes/conversations--*.img; do
    base="$(basename "$img")"
    if [ -e "$DATA/machine/homes/$base" ]; then skip "$base"; continue; fi
    run mv -n "$img" "$DATA/machine/homes/$base"
    did "$base"
    moved=$((moved + 1))
  done
  shopt -u nullglob
  [ "$moved" = 0 ] && skip "no home disk left to move"
  printf '    note    %s is NOT deleted; remove it once every routine has found its files\n' "$DATA/desktop-vm"
else
  skip "no $DATA/desktop-vm/homes — nothing to carry over"
fi

# ---------------------------------------------------------------- 3. .env
say "Rewriting .env (profile name, dead lines, the machine's own bounds)"
if grep -qE '^COMPOSE_PROFILES=.*\bdesktop\b|^(RSCHED_)?DESKTOP_' .env; then
  [ "$APPLY" = 1 ] && cp -p .env ".env.pre-machine.$STAMP"
  [ "$APPLY" = 1 ] || plan "cp .env .env.pre-machine.$STAMP"
  run sed -i -e '/^COMPOSE_PROFILES=/s/\bdesktop\b/machine/' -e '/^\(RSCHED_\)\?DESKTOP_/d' .env
  did "profile renamed to machine, DESKTOP_* lines dropped"
else
  skip ".env carries no desktop profile or DESKTOP_* line"
fi
if [ "$APPLY" = 0 ] && grep -qE '^COMPOSE_PROFILES=.*\bdesktop\b' .env; then
  :     # the rename above, not done in a dry run, is what adds it
elif ! grep -q '^COMPOSE_PROFILES=.*\bmachine\b' .env; then
  if grep -q '^COMPOSE_PROFILES=' .env; then
    run sed -i 's/^COMPOSE_PROFILES=\(.*\)$/COMPOSE_PROFILES=\1,machine/' .env
  else
    [ "$APPLY" = 1 ] && printf 'COMPOSE_PROFILES=machine\n' >> .env || plan "append COMPOSE_PROFILES=machine"
  fi
  did "machine added to COMPOSE_PROFILES"
else
  skip "COMPOSE_PROFILES names machine"
fi

# ---------------------------------------------------------------- 4. the override file
say "Rewriting docker-compose.override.yml"
if [ ! -f docker-compose.override.yml ]; then
  skip "no override file on this host"
else
  before="$(cat docker-compose.override.yml)"
  after="$(python3 deploy/machine/override_to_machine.py docker-compose.override.yml)"
  if [ "$before" = "$after" ]; then
    skip "override already names machine and gives the engine no virtual machine"
  else
    printf '%s\n' "$before" > "${TMPDIR:-/tmp}/rsched-override-before.$STAMP"
    printf '%s\n' "$after"  > "${TMPDIR:-/tmp}/rsched-override-after.$STAMP"
    diff -u --label a/docker-compose.override.yml --label b/docker-compose.override.yml \
      "${TMPDIR:-/tmp}/rsched-override-before.$STAMP" \
      "${TMPDIR:-/tmp}/rsched-override-after.$STAMP" || true
    if [ "$APPLY" = 1 ]; then
      cp -p docker-compose.override.yml "docker-compose.override.yml.pre-machine.$STAMP"
      printf '%s\n' "$after" > docker-compose.override.yml
      ok "desktop block became machine; the engine's /dev/kvm grant is gone"
    else
      plan "apply the diff above"
    fi
  fi
fi

# ---------------------------------------------------------------- 5. the AppArmor profile
say "Loading the machine's AppArmor profile (needs sudo)"
PROF=deploy/machine/apparmor/rsched-machine
[ -f "$PROF" ] || die "$PROF is missing from this checkout"
if [ -f /etc/apparmor.d/rsched-machine ] && cmp -s "$PROF" /etc/apparmor.d/rsched-machine; then
  skip "/etc/apparmor.d/rsched-machine is this checkout's copy"
else
  run sudo install -m 0644 "$PROF" /etc/apparmor.d/rsched-machine
  did "profile installed"
fi
run sudo apparmor_parser -r /etc/apparmor.d/rsched-machine
if [ "$APPLY" = 1 ]; then
  # the kernel's own list is root-only on many hosts; when it cannot be read, the parser's
  # exit status (checked by set -e above) is the evidence, and `docker compose up` is the rest
  LOADED="${RSCHED_APPARMOR_LIST:-/sys/kernel/security/apparmor/profiles}"   # another in the tests
  # Reading is tried, not asked for: the file's mode allows everybody what the kernel then refuses.
  if profiles="$(cat "$LOADED" 2>/dev/null)"; then
    grep -q 'rsched-machine' <<<"$profiles" \
      && ok "profile is loaded in the kernel" \
      || die "the profile did not load — the container will refuse to start"
  else
    ok "apparmor_parser accepted the profile ($LOADED is not readable here, so it is not re-checked)"
  fi
fi

# ---------------------------------------------------------------- 6. build and start
say "Building the machine's image and starting it"
if [ "$SKIP_BUILD" = 1 ]; then
  skip "--skip-build: run 'docker compose build machine && docker compose up -d' yourself"
else
  run docker compose build machine
  run docker compose up -d
  if [ "$APPLY" = 1 ]; then
    printf '    waiting for the broker '
    for _ in $(seq 1 60); do
      if docker logs rsched-machine 2>&1 | grep -q '\[machine\] listening'; then printf ' up\n'; break; fi
      printf '.'; sleep 2
    done
    docker logs rsched-machine 2>&1 | tail -15
    printf '    waiting for the daemon '
    for _ in $(seq 1 60); do
      if rsched drain --resume --holder "$HOLDER" >/dev/null 2>&1; then drained=0; break; fi
      printf '.'; sleep 2
    done
    [ "$drained" = 0 ] || die "the engine's container does not answer: docker logs rsched"
    printf ' up, scheduling resumed\n'
    rsched postdeploy || printf '    note    postdeploy named a problem above\n'
  fi
fi

# ---------------------------------------------------------------- 7. what is left for you
say "Left for you, in the console"
cat <<'LEFT'
    · Settings → Server: set machine_view_url to  http://172.30.7.21:6080/vnc.html
    · Settings → Secrets: delete DESKTOP_VM_TOKEN and DESKTOP_OPERATOR_TOKEN
    · The daemon's next start moves its own settings by itself: it renames the screens'
      address in config.yaml, drops the keys nothing reads, and takes the old token's grant
      from every routine.yaml. Nothing to do.
    · Once every routine has found its files:  rm -rf "$RSCHED_HOME/desktop-vm"
      and  docker image rm rsched-desktop:latest
LEFT
if [ "$APPLY" = 1 ]; then
  printf '\n\033[32mdone\033[0m — backups of this run: *.pre-machine.%s\n' "$STAMP"
else
  printf '\n\033[33mDRY RUN\033[0m — nothing was changed. Re-run with --apply.\n'
fi
