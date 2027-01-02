#!/usr/bin/env bash
# Back up the rsched state as DATED SNAPSHOTS: a local tier, then an off-box mirror of it. Safe to
# run on a schedule.
#
#   deploy/backup.sh [BACKUP_ROOT]        # the LOCAL tier's root; default: RSCHED_BACKUP_LOCAL
#   deploy/backup.sh --help               # the layout, what is kept, and how to restore
#
# Every run writes <root>/snapshots/<YYYY-MM-DD>, in which each file unchanged since the newest
# earlier snapshot is a hard link into it. Snapshots rather than one mirror, because a mirror
# copies damage as faithfully as work. rsync rather than bundle.sh's tarball, because the homes
# are rewritten all day and only the delta is worth moving.
#
# WARNING: the snapshots carry SECRETS — config.yaml's bearer tokens, the Secrets store, the
# messenger session stores, ~/.credentials. The root is created mode 700, which a network share may
# not honour; the script prints the mode it actually got.
#
# The homes are read as the user this runs as, and one unreadable file fails its home and with it
# the night: a Permission denied names a file some container wrote as another uid.
#
# This file holds the settings and the local tier. deploy/state-paths.sh is the inventory, shared
# with bundle.sh; deploy/backup/ holds the rest: settings.sh (where this instance's tiers go),
# attempts.sh (the log of what each attempt cost), guard.sh (what ends a run that is wedged, in
# place of a time limit), trim.sh (fewer files to copy), snapshots.sh (a
# root, its promotion and retention), said.sh (what rsync printed on a failed copy) and offbox.sh.
set -euo pipefail

# Two runs never overlap. BACKUP_LOCK moves the lock; the test suite always does, since the
# container it runs in shares this /tmp.
LOCK="${BACKUP_LOCK:-/tmp/rsched-backup.lock}"
# How long a run waits for the lock before it FAILS. Never a silent exit 0, which systemd would
# read as a snapshot taken.
LOCK_WAIT_S="${LOCK_WAIT_S:-1800}"

# A copy is ended when NOTHING moved between its two ends for this many seconds: rsync's own
# --timeout, which counts its keep-alives too, so a far end that is slow and working is not
# stalled. It is the only limit a copy has; the run as a whole has none (deploy/backup/guard.sh).
STALL_S="${STALL_S:-3600}"

# The share stopped hard-linking when its used space grew by more than BOTH bounds: this multiple
# of what rsync transferred, and this many KiB. Overridden only by the tests.
HARDLINK_ALARM_RATIO="${HARDLINK_ALARM_RATIO:-4}"
HARDLINK_ALARM_FLOOR_KB="${HARDLINK_ALARM_FLOOR_KB:-1048576}"   # 1 GiB

DEPLOY_DIR="$(dirname "${BASH_SOURCE[0]}")"
# shellcheck source=deploy/backup/settings.sh
source "${DEPLOY_DIR}/backup/settings.sh"
read_backup_settings || exit 78          # EX_CONFIG
# shellcheck source=deploy/state-paths.sh
source "${DEPLOY_DIR}/state-paths.sh"
# shellcheck source=deploy/backup/attempts.sh
source "${DEPLOY_DIR}/backup/attempts.sh"
# shellcheck source=deploy/backup/guard.sh
source "${DEPLOY_DIR}/backup/guard.sh"
# shellcheck source=deploy/backup/trim.sh
source "${DEPLOY_DIR}/backup/trim.sh"
# shellcheck source=deploy/backup/snapshots.sh
source "${DEPLOY_DIR}/backup/snapshots.sh"
# shellcheck source=deploy/backup/said.sh
source "${DEPLOY_DIR}/backup/said.sh"
# shellcheck source=deploy/backup/offbox.sh
source "${DEPLOY_DIR}/backup/offbox.sh"

usage() {
  cat <<EOF
usage: deploy/backup.sh [BACKUP_ROOT]        (default: ${RSCHED_BACKUP_LOCAL:-none configured})

Where the tiers go is in ${BACKUP_SETTINGS_FILE},
which deploy/backup.instance.example documents; a variable of the environment wins over it.

TWO TIERS, in this order: a local disk finishes in minutes while a network share may not finish at
all, and a disk in this box does not survive losing the box.
  1. the LOCAL disk  ${RSCHED_BACKUP_LOCAL:-(RSCHED_BACKUP_LOCAL is not set)}
     the nightly snapshot. BACKUP_ROOT names this tier when given; with neither, none is taken.
  2. the OFF-BOX copy  ${RSCHED_MIRROR-(RSCHED_MIRROR is not set)}
     brought up to date FROM the newest local snapshot, after that one is complete and stamped, so
     its slowness or failure never fails or delays the local tier. It is what survives losing this
     box. MIRROR_ROOT moves it, and the file's ssh settings then do not apply; SKIP_OFFBOX=1, or an
     empty MIRROR_ROOT or RSCHED_MIRROR, runs the local tier alone. With neither variable set the
     night FAILS after its local snapshot, so that a tier nobody configured is never mistaken for
     one that ran.
     MIRROR_SSH=user@host sends it over ssh sessions instead of writing to a mounted share, which
     on sshfs costs one round trip per file. MIRROR_SSH_ROOT is then the root as that host spells
     it, and MIRROR_SSH_KEY names the identity.
Two runs never overlap: a second one waits up to LOCK_WAIT_S (1800) seconds for the first and
then FAILS, never skips silently. BACKUP_LOCK moves the lock.
NO TIME LIMIT ends a run. A copy that still moves is never cut for taking long; one that moved
nothing for STALL_S (${STALL_S}) seconds is ended as stalled, a failed attempt, and the next run
carries on in what it left. The steps that are no copy get WEDGE_S (${WEDGE_S}) seconds together,
after which the run is ended as wedged on a target that stopped answering.
BOTH tiers are refused unless their target is on a mounted filesystem of its own: an unplugged
drive must never make the snapshot land on the root disk and report success. A refused local tier
is a failed backup; a refused off-box one is recorded, and the local snapshot stands.
Each tier keeps its own stamps, so the postdeploy backup-freshness check and the daemon's backup
watch name WHICH tier is stale. What each attempt cost is one line in
~/routines/.control/backup-attempts.jsonl.

Every run writes BACKUP_ROOT/snapshots/<YYYY-MM-DD> (this host's local date; a second run the
same day refreshes that day's): a complete copy of every data home deploy/state-paths.sh lists,
in which each file unchanged since the newest earlier snapshot is a hard link, not a copy. It is
built under a temporary name and takes its date only once every home copied, so a failed run
leaves no snapshot behind — the next run carries on in that folder rather than starting over.
BACKUP_ROOT/latest points at the newest complete one.
After a successful run it keeps the ${KEEP_DAILY} newest snapshots, plus the newest of each of the
${KEEP_WEEKLY} most recent older ISO weeks that have one, and deletes the rest.

WHAT THE OFF-BOX TIER LEAVES OUT: the .libreoffice and per-routine .secrets caches, which
regenerate, and a routine's run directories (routines/<routine>/runs/<YYYYMMDD-HHMMSS>) more than
${KEEP_RUNS_DAYS} days old. KEEP_RUNS_DAYS moves that age, and 0 mirrors every run. The LOCAL tier
carries all of it. A routine's state/, .memory/, LEDGER.md, audit/, questions/ and artifacts/ are
carried whole on both tiers at any age, and so are conversations/ and background/.
So restore a transcript from the local tier, or from an off-box snapshot taken while it was fresh.
Loose git objects are packed before the copy, which loses no history (GC_REPOS=0 switches it off).

How to restore a home — with the service stopped, so nothing writes it while it is copied back:
  docker compose stop rsched          (host install: systemctl --user stop routine-scheduler)
  rsync -a --delete BACKUP_ROOT/snapshots/<YYYY-MM-DD>/<home>/ ~/<home>/
  docker compose start rsched
<home> is a path as the inventory lists it: routines, conversations, .config/routine-scheduler,
… (for chrome-profile, stop the chrome sidecar too). --delete makes the home exactly what the
snapshot holds, so it also removes what no snapshot carries — .venv, __pycache__, a workspace's
excluded bulk — each of which rebuilds on first use or by its own setup.
From an OFF-BOX snapshot leave --delete out: it would remove every run and cache that tier omits.
One conversation or file is a plain copy:
  cp -a BACKUP_ROOT/snapshots/<YYYY-MM-DD>/conversations/<id> ~/conversations/
A whole host from nothing: rsync -a BACKUP_ROOT/latest/ ~/ — then start it the way a migrated
host starts (deploy/DOCKER.md, step 3).
Never edit a file inside a snapshot: an unchanged file is ONE file every snapshot shares.
EOF
}

# The root's used space in KiB, or nothing when df cannot answer: a cost report never takes the
# script down.
share_used_kb() { df -P -k "${SNAPS}" 2>/dev/null | awk 'NR==2 {print $3}' || true; }

# KiB → a human figure.
human_kb() {
  awk -v kb="${1:-0}" 'BEGIN {
    split("K M G T", u, " ");
    v = kb; i = 1;
    while (v >= 1024 && i < 4) { v /= 1024; i++ }
    printf (v < 10 && i > 1) ? "%.1f%s\n" : "%.0f%s\n", v, u[i];
  }'
}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  -*)        usage >&2; exit 2 ;;
esac
ROOT="${1:-${RSCHED_BACKUP_LOCAL:-}}"
if [ -z "${ROOT}" ]; then
  echo "NO BACKUP TARGET — RSCHED_BACKUP_LOCAL is not set, so this run took NO snapshot. Set it in" >&2
  echo "                   ${BACKUP_SETTINGS_FILE} (deploy/backup.instance.example shows how)." >&2
  begin_attempt local
  end_attempt refused "" "RSCHED_BACKUP_LOCAL is not set: no target is configured"
  exit 78
fi
# Absolute, because --link-dest reads a relative DIR against the DESTINATION, not the cwd.
case "${ROOT}" in /*) ;; *) ROOT="${PWD}/${ROOT}" ;; esac

exec 9>"${LOCK}"
if ! flock -w "${LOCK_WAIT_S}" 9; then
  echo "another backup still holds ${LOCK} after ${LOCK_WAIT_S}s — this run took NO snapshot" >&2
  exit 75
fi

trap on_exit EXIT
trap 'on_terminated TERM' TERM
trap 'on_terminated INT' INT
start_guard
begin_attempt local
reach_parent_of "${ROOT}"
if ! refuse_unless_mounted "${ROOT}" "local tier"; then
  end_attempt refused "" "${ROOT} is not on a mounted disk of its own"
  exit 1
fi

mkdir -p "${ROOT}"
chmod 700 "${ROOT}" 2>/dev/null || true

SNAPS="${ROOT}/snapshots"
WORK="${SNAPS}/.in-progress"
TODAY="$(date +%F)"
SAID_DIR="${ROOT}/failed-copies"

# The attempt's stamp, beside the completion one it is compared with: an attempt older than any run
# may last with no completion after it failed, and that needs no word from the killed run.
date -Iseconds > "${ROOT}/.rsched-backup-started"

rsched_collect_state_paths
mkdir -p "${SNAPS}"

RSYNC_EXCLUDES=()
for x in "${STATE_EXCLUDES[@]}"; do RSYNC_EXCLUDES+=("--exclude=${x}"); done

# A run carries on in the folder an interrupted one left, since what it holds is work done. With
# --delete the result is still exactly what the homes hold: a file lost since, a half-written temp
# file and anything an exclude names all go. Only when resuming; a fresh folder holds nothing to
# delete, and listing every new directory again costs time.
RESUME=()
if [ -d "${WORK}" ]; then RESUME=(--delete --delete-excluded); fi

# Unchanged files link to the newest COMPLETE snapshot — on a rerun, this morning's own.
base="$(snapshot_names "${ROOT}" | tail -1)"
LINK_DEST=()
if [ -n "${base}" ]; then LINK_DEST=("--link-dest=${SNAPS}/${base}"); fi

echo "snapshot ${HOME} → ${SNAPS}/${TODAY}"
echo "  target device $(stat -c %d "$(dirname "${ROOT}")") (home is $(stat -c %d "${HOME}")) — distinct, good"
echo "  mode: $(stat -c %A "${ROOT}")"
if [ -n "${base}" ]; then
  echo "  files unchanged since ${base} are hard-linked to it, not copied"
else
  echo "  no earlier snapshot — this one is a full copy"
fi
if [ "${#RESUME[@]}" -gt 0 ]; then
  echo "  carrying on in the folder an interrupted run left — what it already holds is not copied again"
fi
# For the off-box tier alone; the local snapshot carries every run.
collect_aged_runs
# Before the walk, so the snapshot copies packfiles rather than the loose objects they replace.
pack_loose_objects
echo

mkdir -p "${WORK}"
started=$(date +%s)
share_used_before="$(share_used_kb)"
transferred_kb=0                       # summed from each home's rsync --stats
failed=()
stalled=""                             # the home whose copy stalled, which ended the walk
for p in "${STATE_PATHS[@]}"; do
  printf '  %-42s ' "${p}"
  # --relative from the `/./`: rsync sees every file under its HOME-relative name, as tar does in
  #   bundle.sh, which is what makes STATE_EXCLUDES mean the same to both.
  # --one-file-system: a routine bound to a remote machine has its share mounted inside its own
  #   directory while it runs, and that is another host's data.
  # Never --inplace: a file is shared with every earlier snapshot that linked it, so an update must
  #   be a new file.
  # --no-owner --no-group: a share may not represent them, and --link-dest links a file only when
  #   every preserved attribute matches.
  # --omit-link-times: SFTP cannot set a symlink's own times, and that failure is exit 23.
  rc=0
  copy_begins
  out=$(rsync -a -R -x --no-owner --no-group --omit-link-times --stats "--timeout=${STALL_S}" \
             "${LINK_DEST[@]}" \
             "${RESUME[@]}" "${RSYNC_EXCLUDES[@]}" "${HOME}/./${p}/" "${WORK}/" 2>&1) || rc=$?
  copy_ends
  # 24 is "some files vanished before they could be transferred", routine on a live instance: the
  # copy still holds everything that existed throughout.
  if [ "${rc}" -eq 0 ] || [ "${rc}" -eq 24 ]; then
    xfer=$(echo "${out}" | awk -F': *' '/Number of regular files transferred/ {print $2}')
    sent=$(echo "${out}" | awk -F': *' '/Total transferred file size/ {print $2}')
    home_kb=$(echo "${out}" | awk -F': *' '/Total transferred file size/ {
                 gsub(/[^0-9]/, "", $2); if ($2 != "") printf "%d\n", $2 / 1024; }')
    transferred_kb=$(( transferred_kb + ${home_kb:-0} ))
    vanished=""
    if [ "${rc}" -eq 24 ]; then
      vanished=", $(echo "${out}" | grep -c '^file has vanished' || true) vanished mid-copy"
    fi
    echo "ok  (${xfer:-0} files, ${sent:-0}${vanished})"
  else
    echo "FAILED"
    failed+=("${p}")
    keep_rsync_said local "${p}" "${rc}" "${out}"
    # A disk that stopped answering would cost every later home the same wait.
    if [ "${rc}" -eq "${RSYNC_STALLED}" ]; then
      stalled="${p}"
      echo "  ${p}: nothing moved for ${STALL_S}s — the later homes are not tried" >&2
      break
    fi
  fi
done

elapsed=$(( $(date +%s) - started ))
echo

if [ ${#failed[@]} -gt 0 ]; then
  echo "INCOMPLETE — these homes did not copy: ${failed[*]}" >&2
  echo "             no snapshot was kept and latest is unchanged   elapsed: ${elapsed}s" >&2
  if [ -n "${stalled}" ]; then
    end_attempt failed "" \
      "$(said_note "the copy of ${stalled} $(stalled_words); the homes after it were not tried")"
  else
    end_attempt failed "" "$(said_note "these homes did not copy: ${failed[*]}")"
  fi
  exit 1
fi

# The one home a torn copy breaks: a LevelDB store the sidecar rewrites continuously.
if [ -e "${HOME}/chrome-profile" ]; then
  echo "note: chrome-profile was copied live and may be torn. For a consistent copy of the"
  echo "      browser sessions (a rerun refreshes today's snapshot):"
  echo "      docker compose stop chrome && deploy/backup.sh && docker compose start chrome"
  echo
fi

promote_snapshot "${ROOT}" "${TODAY}"
end_attempt complete

# What the snapshot cost: rsync's own figure, and the root's used space as the check on it. A root
# that stopped hard-linking grows by a full copy while the transfer stays small. Not `du`, which
# cannot recognise a hard link on sshfs, where every path has an inode of its own.
share_used_after="$(share_used_kb)"
echo "snapshot ${TODAY}: rsync transferred $(human_kb "${transferred_kb}") (its own --stats total)   elapsed: ${elapsed}s"
if [ -n "${share_used_before}" ] && [ -n "${share_used_after}" ]; then
  delta_kb=$(( share_used_after - share_used_before ))
  if [ "${delta_kb}" -lt 0 ]; then delta_kb=0; fi
  echo "           the share's used space moved $(human_kb "${delta_kb}") — hard links intact when that is not far above the transfer"
  if [ "${transferred_kb}" -gt 0 ] \
     && [ "${delta_kb}" -gt $(( transferred_kb * HARDLINK_ALARM_RATIO )) ] \
     && [ "${delta_kb}" -gt "${HARDLINK_ALARM_FLOOR_KB}" ]; then
    echo "WARNING: the share grew $(human_kb "${delta_kb}") for a $(human_kb "${transferred_kb}") transfer." >&2
    echo "         That is what a share UNABLE TO HARD-LINK looks like: rsync copies instead of" >&2
    echo "         linking, so every snapshot costs a full copy and retention will fill the share." >&2
    echo "         Check that ${SNAPS} is on a filesystem supporting hard links." >&2
  fi
fi

prune_snapshots "${ROOT}" "${TODAY}"

# The off-box tier. RSCHED_MIRROR is the name the settings and readmodels/backup_state use. An EXPLICIT
# empty value of either means "local tier only", so this asks whether it is set, not whether it is
# empty: a tier nobody configured fails the night, or losing the settings would drop it in silence.
if [ -z "${MIRROR_ROOT+set}" ] && [ -n "${RSCHED_MIRROR+set}" ]; then MIRROR_ROOT="${RSCHED_MIRROR}"; fi
status=0
if [ -n "${MIRROR_ROOT+set}" ] && { [ -z "${MIRROR_ROOT}" ] || [ "${MIRROR_ROOT}" = "${ROOT}" ]; }; then
  echo "off-box mirror: not configured (MIRROR_ROOT empty) — local tier only"
elif [ "${SKIP_OFFBOX:-0}" != "0" ]; then
  echo "off-box mirror: skipped (SKIP_OFFBOX=${SKIP_OFFBOX})"
elif [ -z "${MIRROR_ROOT+set}" ]; then
  echo "NO OFF-BOX TARGET — RSCHED_MIRROR is not set, so nothing left this box. The LOCAL snapshot" >&2
  echo "                    ${TODAY} is complete. Set it in ${BACKUP_SETTINGS_FILE}," >&2
  echo "                    or set it to nothing there to run the local tier alone." >&2
  begin_attempt offbox
  end_attempt refused "" "RSCHED_MIRROR is not set: no off-box target is configured"
  status=78
elif [ -n "${MIRROR_SSH}" ]; then
  echo "off-box mirror → ${MIRROR_SSH}:${MIRROR_SSH_ROOT:-${MIRROR_ROOT}} (rsync over ssh)"
  mirror_offbox_ssh "${MIRROR_SSH_ROOT:-${MIRROR_ROOT}}" "${TODAY}" || true
else
  echo "off-box mirror → ${MIRROR_ROOT}"
  mirror_offbox_share "${MIRROR_ROOT}" "${TODAY}" || true
fi

echo "done."
exit "${status}"
