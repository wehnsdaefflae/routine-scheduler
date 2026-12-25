#!/usr/bin/env bash
# Back up the rsched STATE to another machine as DATED SNAPSHOTS. Safe to run on a schedule.
#
#   deploy/backup.sh [BACKUP_ROOT]        # default: /mnt/sshd_volume1/rsched-backup
#   deploy/backup.sh --help               # the layout, what is kept, and how to restore
#
# Why this exists next to bundle.sh: that one writes a frozen tarball for a ONE-SHOT host move,
# where the source is decommissioned immediately afterwards. This data does not hold still —
# `routines` and `conversations` are rewritten by every run (~1600 files / ~90 MB a day), so a
# tarball is stale within minutes and a nightly re-tar would move gigabytes to capture
# megabytes. rsync moves only the delta, which is what recurring protection needs.
#
# Why dated snapshots and not one mirror: a mirror copies DAMAGE as faithfully as work. A run
# that wrecked state at 01:00 was copied over the last good copy at 03:30, and a deleted
# conversation survived in it only until the next night. So every run writes a folder of its
# own, <root>/snapshots/<YYYY-MM-DD>, and `--link-dest` hard-links each file that did not change
# since the newest earlier snapshot: a snapshot costs only what changed, and every one is still
# a whole copy on its own. `prune_snapshots` keeps 14 daily and 8 weekly. An unchanged file is
# therefore ONE file shared by every snapshot that holds it — never edit inside a snapshot.
#
# It reads the SAME inventory as bundle.sh (deploy/state-paths.sh), so the two cannot drift.
#
# WARNING: the snapshots carry SECRETS — the bearer tokens in config.yaml and the Secrets store
# beside it in ~/.config/routine-scheduler/ (the model gateway's keys among them), the messenger
# session stores, plus ~/.credentials when that optional file-based mechanism is used at all.
# The root is created mode 700, but a network share may not honour that; the script prints the
# mode it actually got, so read it.
#
# It reads every home as the user it runs as, so a file it may not read fails that home, and
# then the whole night (below). Every container that writes a home writes as that same uid
# (deploy/state-paths.sh); a Permission denied here names a file something wrote as another.
set -euo pipefail

# TWO TIERS (R3204, operator 2026-11-05). The nightly snapshot goes to the LOCAL 500 GB USB disk
# first, because the NAS target is sshfs at one round trip per file and ~167k files cannot finish
# inside the unit's TimeoutStartSec=4h — no snapshot completed between 2026-11-01 and this change.
# A local ext4 disk does the same --link-dest snapshot in minutes. It does NOT replace the off-box
# copy: a disk in this box does not survive losing the box, so the NAS mirror runs afterwards as a
# SEPARATE step whose slowness or failure can neither fail nor delay the local snapshot.
DEFAULT_ROOT=/mnt/usb500/rsched-backup
#: The off-box tier, brought up to date FROM the newest local snapshot. Empty disables the step.
DEFAULT_MIRROR_ROOT=/mnt/sshd_volume1/rsched-backup
#: The lock that keeps two runs from racing. BACKUP_LOCK moves it, and the test suite always does:
#: the suite runs this very script inside the engine container, whose /tmp IS the host's /tmp, so on
#: the shared default a release gate's test run held the nightly's lock and the 2026-11-09 01:09
#: snapshot was skipped.
LOCK="${BACKUP_LOCK:-/tmp/rsched-backup.lock}"
#: How long a run waits for that lock before it FAILS. A held lock used to exit 0 "nothing to do",
#: which systemd reads as a snapshot taken: no OnFailure push, no stamp, and nothing said until the
#: backup watch noticed days later. Waiting covers a manual run that overlaps the timer.
LOCK_WAIT_S="${LOCK_WAIT_S:-1800}"
KEEP_DAILY=14
KEEP_WEEKLY=8

# How much RUN HISTORY a nightly snapshot carries, and the only thing here that is DROPPED rather
# than kept. D235, the operator's answer to F830 verbatim: "Exclude runs/ older than N days from
# the snapshot (keep state/, .memory/, LEDGER, audit/) — biggest cut, loses old transcripts
# off-box". The snapshot had stopped completing inside the unit's TimeoutStartSec=4h — no complete
# one between 2026-11-01 and 2026-11-05 — and the share is sshfs, one round trip per file.
#
# N is 7, MEASURED 2026-11-05 on the live instance: `routines/*/runs/<ts>/` held 17,619 of the
# 182,231 files this script transfers, 13,147 of them older than seven days (~6 % of the night's
# round trips, ~13 minutes of a run whose one success took 3 h 31 m). Shortening it buys little
# more — older than 3 days is 16,338 files, 3,191 beyond N=7 — and a transcript is read while it
# is recent, so seven days is where the loss stops being free and the saving stops growing.
# This cut ALONE does not restore a comfortable margin, and the measurement that says so is in
# the commit message: the bulk is elsewhere (69,251 git loose objects across the routine repos,
# 38 % of the set), which is not what he decided and is raised separately.
#
# WHAT IS NOT LOST: an aged-out run directory stays in every EARLIER snapshot that carried it
# while it was fresh — retention keeps 14 daily + 8 weekly — so this drops it from tonight's copy,
# not from the backup root. Only `routines/*/runs/<ts>` ages out; a routine's `state/`, `.memory/`,
# `LEDGER.md` and `audit/` are carried whole at any age, as he wrote, and so are `conversations/`
# and `background/` (a conversation is irreplaceable and is not a run directory).
# KEEP_RUNS_DAYS=0 carries every run directory, whatever its age.
#
# WHY IT IS NOT IN STATE_EXCLUDES: `deploy/bundle.sh` reads that same inventory to write the
# one-shot MIGRATION tarball, whose source host is decommissioned immediately afterwards — that
# copy has to be complete, and ageing anything out of it would lose the only copy. The two
# consumers therefore differ here deliberately, which is what
# tests/test_backup_run_age.py pins.
KEEP_RUNS_DAYS="${KEEP_RUNS_DAYS:-7}"

# What the OFF-BOX tier alone leaves out, beside the aged run directories. The local tier carries
# these: they are working files, and on a local disk their file count costs nothing.
#
# Measured on this instance 2026-11-05, over the set rsync actually walks (182,231 files / 8.68 GB,
# ~209,000 round trips including directories): `.libreoffice` is 14,312 files (14,302 of them one
# routine's) and routine `.secrets` caches are 22,093 (all of them one routine's generated restic
# file lists and a backup log). Together ~20% of the round trips, for files that regenerate.
# The operator's answer to that measurement, verbatim: "both (a) and (b)" — (b) being "exclude
# .libreoffice and routine .secrets caches from the OFF-BOX tier only — another ~20%, and those
# working files stay on the local tier".
#
# These are NOT in deploy/state-paths.sh's STATE_EXCLUDES, deliberately: that list is shared with
# bundle.sh's migration tarball, which must be COMPLETE because its source host is decommissioned
# straight afterwards, and a drift test holds the two consumers to one list. A tier-specific
# exclusion belongs to the tier.
OFFBOX_EXCLUDES=(
  '.libreoffice'
  'routines/*/.secrets'
)

# Pack each routine repo's loose git objects before the snapshot, because a loose object is ONE
# FILE and therefore one sshfs round trip. Measured the same day: 69,251 loose objects — 38% of
# the whole transferred set (routines/.git 61,482, the libraries home 4,225, this checkout 3,544)
# — which `git gc` turns into a handful of packfiles while losing nothing: the history is packed,
# not pruned. The operator's (a), from the same answer.
#
# A repo whose loose count is over OUR OWN floor is packed, so a nightly run costs nothing on a
# repo nobody touched. Every failure is swallowed and reported — a repo that cannot be packed is
# a repo that gets snapshotted as it is, never a failed backup.
#
# THE DECISION IS OURS, NOT `gc --auto`'S, and that is what makes this step do anything at all.
# Shipped as `gc --auto`, it packed NOTHING on this host for as long as it existed — measured
# 2026-11-24 from the unit's own journal, "44687 loose before, 44687 after (0 repo(s) packed)",
# against 45,277 loose objects spread over 30 repos. TWO independent reasons, both measured:
#   - git's `gc.auto` default is 6,700 loose objects in ONE repository, and the largest repo here
#     holds 4,344. The count that costs sshfs round trips is the SUM over the homes being
#     snapshotted; git's threshold asks about one repository at a time. Only our question is
#     about the backup.
#   - and `gc --auto` does not COUNT loose objects at all: it samples one fanout directory
#     (`objects/17`) and multiplies by 256. A repo with 36 loose objects has an empty `objects/17`
#     and so an estimate of 0, which packs nothing at ANY threshold — `gc.auto=1` included. An
#     estimator cannot be tuned into a count.
# So the floor is read against the count we already have from `find`, and the gc that follows is
# unconditional. GC_LOOSE_FLOOR is that floor: a repo holding more than this many loose objects is
# packed, because each one is a file and so one round trip over the share. Measured the same day:
# the largest repo packed 4,344 -> 0 loose in 10 s, a median one 1,653 -> 0 in 5.5 s, so packing
# every repo over the floor costs minutes on the local disk once and saves ~45,000 round trips on
# every off-box mirror afterwards.
GC_LOOSE_FLOOR="${GC_LOOSE_FLOOR:-200}"
#
# Two more settings, each for a measured hazard rather than for taste:
#   gc.autoDetach=false — git's default is TRUE, so a gc --auto that finds work to do FORKS and
#     returns immediately. The one thing this step must guarantee is that the packing is finished
#     before rsync walks the objects, and a detached gc rewriting them mid-walk is worse than not
#     packing at all: it is the snapshot reading a directory while its files are replaced.
#   --no-prune — packing loses no history, and pruning could: a routine's run may have just
#     written an object nothing references yet, and a BACKUP is the last place that should decide
#     such an object is garbage. --no-prune still empties the loose directories (measured), so the
#     round trips go away without anything being deleted.
GC_REPOS="${GC_REPOS:-1}"

# shellcheck source=deploy/state-paths.sh
source "$(dirname "${BASH_SOURCE[0]}")/state-paths.sh"

usage() {
  cat <<EOF
usage: deploy/backup.sh [BACKUP_ROOT]        (default: ${DEFAULT_ROOT})

TWO TIERS, in this order:
  1. the LOCAL disk  ${DEFAULT_ROOT}
     the nightly snapshot, built here because a local ext4 disk finishes in minutes.
  2. the OFF-BOX share  ${DEFAULT_MIRROR_ROOT}
     brought up to date FROM the newest local snapshot, as a separate step AFTER the local one is
     complete and stamped. Its slowness or failure never fails or delays the local snapshot — it
     is sshfs at one round trip per file, which is why nothing completed for four days when it
     was the only tier. Set MIRROR_ROOT to move it, SKIP_OFFBOX=1 to run the local tier alone.
     MIRROR_SSH=user@host sends this tier over ONE SSH SESSION instead of writing to a mounted
     share, and MIRROR_ROOT is then the path on that host. Measured over the same real
     directory, 1,563 files: 20.85 s walking it through the share, 0.42 s in one ssh session.
     MIRROR_SSH_KEY names the identity; unset, the share-writing tier runs exactly as before.
Two runs never overlap: a second one waits up to LOCK_WAIT_S (1800) seconds for the first and
then FAILS, never skips silently. BACKUP_LOCK moves the lock (the test suite uses its own).
A disk in this box does not survive losing the box, so the off-box copy is not optional; it is
second because a complete local snapshot every night is worth more than a half-finished remote
one. BACKUP_ROOT names the LOCAL tier when given. BOTH tiers are refused unless their target is
on a mounted filesystem of its own — an unplugged drive must never make the snapshot land on the
root disk and report success — and a refusal is a failed backup, surfaced like any other.
Each tier keeps its own stamps, so the postdeploy backup-freshness check and the daemon's backup
watch name WHICH tier is stale rather than reporting the newer of the two.

Every run writes BACKUP_ROOT/snapshots/<YYYY-MM-DD> (this host's local date; a second run the
same day refreshes that day's): a complete copy of every data home deploy/state-paths.sh lists,
in which each file unchanged since the newest earlier snapshot is a hard link, not a copy. It is
built under a temporary name and takes its date only once every home copied, so a failed run
leaves no snapshot behind — the next run carries on in that folder rather than starting over.
BACKUP_ROOT/latest points at the newest complete one.
After a successful run it keeps the ${KEEP_DAILY} newest snapshots, plus the newest of each of the
${KEEP_WEEKLY} most recent older ISO weeks that have one, and deletes the rest.

WHAT THE OFF-BOX TIER LEAVES OUT, beside the aged runs below: the .libreoffice and per-routine
.secrets caches. Both regenerate, and measured over the set rsync walks (182,231 files) they are
~20% of its round trips — 14,312 and 22,093 files, each almost entirely one routine's. The LOCAL
tier carries them: on a local disk their file count costs nothing. Loose git objects are packed
first (GC_REPOS=0 switches that off): 69,251 of them were 38% of the set, one file and one round
trip each, and packing them loses no history.

RUN HISTORY is carried in full on the LOCAL tier and aged out of the OFF-BOX one. A routine's run
directory (routines/<routine>/runs/<YYYYMMDD-HHMMSS>) stops being mirrored off-box once it is
more than ${KEEP_RUNS_DAYS} days old, because on an sshfs share every file is a round trip and
run folders are most of the file count; the local snapshot keeps every one of them, since on a
local disk that cost does not exist. An aged-out run stays in every OFF-BOX snapshot taken while
it was fresh, so the history is there until retention drops those snapshots — it is just not
re-copied nightly. A routine's state/, .memory/, LEDGER.md, audit/, questions/ and artifacts/ are
carried whole on both tiers at any age, and so are conversations/ and background/.
KEEP_RUNS_DAYS=0 mirrors every run directory off-box too.
So: restore a recent transcript from the local tier, and expect the off-box copy of a snapshot
older than ${KEEP_RUNS_DAYS} days to hold that night's recent runs rather than the fleet's whole
history — for an older transcript off-box, restore from the older snapshot that still holds it.

How to restore a home — with the service stopped, so nothing writes it while it is copied back:
  docker compose stop rsched          (host install: systemctl --user stop routine-scheduler)
  rsync -a --delete BACKUP_ROOT/snapshots/<YYYY-MM-DD>/<home>/ ~/<home>/
  docker compose start rsched
<home> is a path as the inventory lists it: routines, conversations, .config/routine-scheduler,
… (for chrome-profile, stop the chrome sidecar too). --delete makes the home exactly what the
snapshot holds, so it also removes what no snapshot carries — .venv, __pycache__, a workspace's
excluded bulk — each of which rebuilds on first use or by its own setup.
One conversation or file is a plain copy:
  cp -a BACKUP_ROOT/snapshots/<YYYY-MM-DD>/conversations/<id> ~/conversations/
A whole host from nothing: rsync -a BACKUP_ROOT/latest/ ~/ — then start it the way a migrated
host starts (deploy/DOCKER.md, step 3).
Never edit a file inside a snapshot: an unchanged file is ONE file every snapshot shares.
EOF
}

# The share's used space in KiB, "" when df cannot answer (a share that vanished mid-run must not
# take the script down over a cost report). Read before and after the transfer: the delta is what
# the snapshot actually cost the share, which is the check on rsync's own figure (F603).
share_used_kb() { df -P -k "${SNAPS}" 2>/dev/null | awk 'NR==2 {print $3}'; }

# KiB → a human figure, so the cost line reads like the du line it replaces.
human_kb() {
  awk -v kb="${1:-0}" 'BEGIN {
    split("K M G T", u, " ");
    v = kb; i = 1;
    while (v >= 1024 && i < 4) { v /= 1024; i++ }
    printf (v < 10 && i > 1) ? "%.1f%s\n" : "%.0f%s\n", v, u[i];
  }'
}

# When the df delta means "this share stopped hard-linking" rather than "another writer touched
# it": BOTH bounds must be crossed. Overridable so the arithmetic can be exercised without a
# gigabyte of real bytes; nothing in production sets them.
HARDLINK_ALARM_RATIO="${HARDLINK_ALARM_RATIO:-4}"
HARDLINK_ALARM_FLOOR_KB="${HARDLINK_ALARM_FLOOR_KB:-1048576}"   # 1 GiB

# The complete snapshots, oldest first. Only a run that finished gives a folder a date for a
# name, so this is exactly what a run may link against, `latest` may name and retention counts.
snapshot_names() {
  local d
  for d in "${SNAPS}"/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]; do
    if [ -d "${d}" ]; then printf '%s\n' "${d##*/}"; fi
  done | LC_ALL=C sort
}

# Re-pointed by RENAMING a fresh link over the old one — never `ln -sf`, which unlinks and then
# creates — so a reader (a restore, a check on the share) never finds `latest` missing.
point_latest_at() {
  ln -sfn "snapshots/$1" "${ROOT}/.latest.new"
  mv -Tf "${ROOT}/.latest.new" "${ROOT}/latest"
}

# The run directories tonight's snapshot AGES OUT, as rsync exclude patterns in a file (D235).
# Written to a file rather than argv because the list grows with the fleet's history — 583 of them
# on the live instance the night this was measured — and one of them is one `--exclude` each.
#
# The DIRECTORY NAME is the authority on a run's age, never its mtime: a run id is always
# `<YYYYMMDD>-<HHMMSS>` UTC, while mtimes move when anything re-reads or rewrites a run folder.
# A directory whose name is not that shape is KEPT — an unparseable name must never be read as
# "old", which is the direction that loses data.
#
# The patterns carry no leading `/` and one trailing `/`, the shape the inventory's own anchored
# excludes use: matched against the END of the path rsync sees (`routines/<r>/runs/<ts>`, because
# the `/./` in the source makes every path home-relative) and restricted to a directory. Excluding
# the directory excludes everything under it, which is the whole point — one pattern, not one per
# transcript. When a run is resumed, `--delete-excluded` then also removes it from a leftover
# folder an interrupted run left, so a resumed night converges on the same answer as a fresh one.
#
# ONLY `routines/*/runs/<ts>` ages out. `conversations/` is routine-shaped and may hold run
# folders of its own: it is carried WHOLE at any age, because a conversation is irreplaceable and
# the operator's answer named run transcripts, not sessions he had.
RUNS_EXCLUDE_FILE=""
aged_runs=0
# Deletes NOTHING when there is no list, and CANNOT change the script's exit status — both
# measured, because the obvious one-liner `trap 'rm -f "${RUNS_EXCLUDE_FILE:-/dev/null}"' EXIT`
# made every successful night exit 1 and `readmodels/backup_state` would have read each one as a
# failed backup: the `:-` default pointed `rm` at `/dev/null`, which fails Permission denied, and
# under this script's `set -e` a failing command in an EXIT trap becomes the script's status
# (`bash -c 'set -e; trap "rm -f /dev/null" EXIT; exit 0'` → 1; without `set -e` → 0).
# `|| true` rather than a trailing `return 0`, for the same reason: `set -e` abandons the function
# at the failing command, so a `return 0` after it never runs.
cleanup_runs_exclude_file() {
  if [ -n "${RUNS_EXCLUDE_FILE}" ]; then rm -f "${RUNS_EXCLUDE_FILE}" || true; fi
}
trap cleanup_runs_exclude_file EXIT

# Pack the loose git objects of every repository inside the homes being snapshotted, so the
# snapshot copies a few packfiles instead of tens of thousands of single-file objects. Reports one
# line per repo it packed and NEVER fails the night: `git gc` is an optimisation, and a repo that
# cannot be packed is simply snapshotted loose, as every night before this one was.
pack_loose_objects() {
  local before after packed=0 repo
  if [ "${GC_REPOS}" -le 0 ]; then
    echo "  git objects: GC_REPOS=${GC_REPOS} — not packing"
    return 0
  fi
  if ! command -v git >/dev/null 2>&1; then
    echo "  git objects: no git on this host — not packing" >&2
    return 0
  fi
  before=0
  after=0
  # Depth-bounded on purpose: a routine's own repo, a conversation's, and the homes' own — not
  # every nested checkout a routine may have cloned for its work (that is its business, and
  # walking into them could pack a repo mid-write for a job nobody asked about).
  for repo in "${HOME}"/routines/.git "${HOME}"/routines/*/.git \
              "${HOME}"/conversations/.git "${HOME}"/conversations/*/.git \
              "${HOME}"/.local/share/routine-scheduler-libraries/.git; do
    [ -d "${repo}" ] || continue
    local loose
    loose=$(find "${repo}/objects" -type f -path '*/??/*' 2>/dev/null | wc -l)
    before=$(( before + loose ))
    # Under the floor: nothing to win here, and the repo is left completely alone.
    if [ "${loose}" -le "${GC_LOOSE_FLOOR}" ]; then
      after=$(( after + loose ))
      continue
    fi
    # NOT `--auto`, and that is the second half of the same defect. `gc --auto` does not COUNT
    # loose objects: it samples ONE fanout directory (`objects/17`) and multiplies by 256, so it
    # is an estimator for "has this repo been used a lot lately". Measured 2026-11-24: a repo
    # holding 36 loose objects has an empty `objects/17`, so the estimate is 0 and `--auto` packs
    # nothing at ANY threshold — gc.auto=1 included. We already know the real count (`loose`
    # above, from `find`), so the decision is ours and the gc is unconditional once it is made.
    # Still never pruning and never detaching, for the two reasons above.
    if ! git -c gc.autoDetach=false --git-dir="${repo}" gc --no-prune --quiet 2>/dev/null; then
      echo "  git objects: ${repo#"${HOME}/"} could not be packed — snapshotting it as it is" >&2
      after=$(( after + loose ))
      continue
    fi
    local now
    now=$(find "${repo}/objects" -type f -path '*/??/*' 2>/dev/null | wc -l)
    after=$(( after + now ))
    if [ "${now}" -lt "${loose}" ]; then packed=$(( packed + 1 )); fi
  done
  if [ "${before}" -eq 0 ]; then
    echo "  git objects: none loose — nothing to pack"
  else
    echo "  git objects: ${before} loose before, ${after} after (${packed} repo(s) packed) —"
    echo "               each loose object is one file, and on the off-box share one round trip"
  fi
}

collect_aged_runs() {
  local cutoff d ts rel
  if [ "${KEEP_RUNS_DAYS}" -le 0 ]; then
    echo "  run history: KEEP_RUNS_DAYS=${KEEP_RUNS_DAYS} — every run directory is carried"
    return 0
  fi
  if ! cutoff="$(date -u -d "${KEEP_RUNS_DAYS} days ago" +%Y%m%d 2>/dev/null)"; then
    echo "  run history: cannot compute the ${KEEP_RUNS_DAYS}-day cutoff — carrying every run" >&2
    return 0
  fi
  RUNS_EXCLUDE_FILE="$(mktemp "${TMPDIR:-/tmp}/rsched-backup-aged-runs.XXXXXX")"
  for d in "${HOME}"/routines/*/runs/*; do
    [ -d "${d}" ] || continue
    ts="${d##*/}"
    case "${ts}" in [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-*) ;; *) continue ;; esac
    [ "${ts:0:8}" -lt "${cutoff}" ] || continue
    rel="${d#"${HOME}/"}"
    printf '%s/\n' "${rel}" >> "${RUNS_EXCLUDE_FILE}"
    aged_runs=$((aged_runs + 1))
  done
  if [ "${aged_runs}" -eq 0 ]; then
    rm -f "${RUNS_EXCLUDE_FILE}"
    RUNS_EXCLUDE_FILE=""
    echo "  run history: no run directory is older than ${KEEP_RUNS_DAYS} days — all carried"
  else
    echo "  run history: ${aged_runs} run directories older than ${KEEP_RUNS_DAYS} days are not"
    echo "               carried tonight — each stays in the snapshots taken while it was fresh"
  fi
}

# Take a dated snapshot out of every reader's sight NOW — a rename, instant at any size — and leave
# the delete to `empty_discard`. DISCARD is a holding folder rather than one name, so a second
# discard (a same-day rerun, then retention) never has to wait for the first to be deleted.
discard() {
  mkdir -p "${DISCARD}"
  mv -T "${SNAPS}/$1" "${DISCARD}/$1.$$"
}

# The delete itself, and the only one in the script: it runs after the night's snapshot took its
# date and the stamp was written, because on the sshfs share an `rm -rf` is one SFTP round trip per
# file — 10 to 30 minutes for one snapshot, measured. Before 0.473.1 the leftovers of a run cut
# short were deleted FIRST, inside the unit's time limit: one timeout left a half-built folder whose
# delete cost the next run 13-73 minutes of that limit, so it timed out too, and the backup failed
# every night from 2026-10-24 on. Cut short here, it costs nothing — the next run carries on.
empty_discard() {
  rm -rf "${DISCARD}"
}

# Keep the KEEP_DAILY newest snapshots, plus the newest snapshot of each of the KEEP_WEEKLY most
# recent ISO weeks among the older ones — weeks that HAVE a snapshot, so the nights a host was
# down cost no depth — and delete the rest. Called only once a snapshot completed, and it never
# deletes the one this run wrote, whatever a clock set back makes of the order. Each goes by
# `discard` first, so a delete cut short leaves no dated half a restore could pick.
prune_snapshots() {
  local name week seen="" daily=0 weekly=0 pruned=()
  while read -r name; do
    if [ "${daily}" -lt "${KEEP_DAILY}" ]; then daily=$((daily + 1)); continue; fi
    # UTC: a local midnight that daylight saving skips is not a date GNU date will parse
    week="$(date -u -d "${name}" +%G-W%V 2>/dev/null)" || continue   # not a real date: left be
    if [ "${week}" != "${seen}" ]; then
      seen="${week}"
      if [ "${weekly}" -lt "${KEEP_WEEKLY}" ]; then weekly=$((weekly + 1)); continue; fi
    fi
    [ "${name}" != "${TODAY}" ] || continue
    "${DISCARD_IMPL:-discard}" "${name}"
    pruned+=("${name}")
  done < <("${SNAPSHOT_LISTER:-snapshot_names}" | tac)
  echo "retention: ${daily} daily + ${weekly} weekly kept, ${#pruned[@]} pruned${pruned[*]:+: ${pruned[*]}}"
}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  -*)        usage >&2; exit 2 ;;
esac
ROOT="${1:-${DEFAULT_ROOT}}"
# Absolute, because --link-dest reads a relative DIR against the DESTINATION, not the cwd.
case "${ROOT}" in /*) ;; *) ROOT="${PWD}/${ROOT}" ;; esac

# Never let two runs overlap — a scheduled run that is still copying when the next fires would
# have two rsyncs racing to build, rename and prune the same snapshots.
exec 9>"${LOCK}"
if ! flock -w "${LOCK_WAIT_S}" 9; then
  echo "another backup still holds ${LOCK} after ${LOCK_WAIT_S}s — this run took NO snapshot" >&2
  exit 75
fi

# Touch the path first: a direct autofs mount only attaches on access, so the off-box share must
# be reached before anything can be learnt about it.
mkdir -p "$(dirname "${ROOT}")" 2>/dev/null || true
ls "$(dirname "${ROOT}")" >/dev/null 2>&1 || true

home_dev="$(stat -c %d "${HOME}")"
home_mount="$(stat -c %m "${HOME}" 2>/dev/null || echo /)"

# THE LOAD-BEARING CHECK, and both tiers pass through it. It prints nothing on success and
# REFUSES a target that is not on a mounted filesystem of its own.
#
# The operator's order (R3204 step 3) was `mountpoint -q`, and the rule here is its STRONGER
# form, because a literal `mountpoint -q` on the root's parent is both too weak and too strict:
#   - too weak in the case it was asked for. An unplugged USB disk leaves an ordinary empty
#     directory behind, and a snapshot landing there fills the ROOT DISK while reporting success.
#     `mountpoint` catches that only if the snapshot root's parent is itself the mount; a root one
#     level deeper (`/mnt/usb500/backups/rsched-backup`) passes it while being just as wrong. The
#     device comparison below does not catch it either when $HOME is a filesystem of its own —
#     then the unplugged target is on `/`, $HOME is on `/home`, the devices differ, and the
#     snapshot lands on the root disk exactly as the order feared.
#   - too strict for the only honest offline test of this script, which drives it against a root
#     on a second filesystem (`/dev/shm/<mkdtemp>/…` — see tests/test_backup_snapshots.py). That
#     directory is a real filesystem apart from $HOME but is not itself a mountpoint, so a
#     literal check would make every property of this script untestable.
# So: resolve the mount the target ACTUALLY lives on (`stat -c %m`, which is `mountpoint`'s own
# question asked of a path at any depth) and refuse it when it is the root filesystem, or the
# mount $HOME is on, or the same device as $HOME. A backup on the root disk is the one thing a
# backup may never be, and that is the predicate.
#
# A refusal is a failed backup and exits non-zero, so the unit's OnFailure= push and
# readmodels/backup_state see it like any other failure — which is what step 3 is for while
# /mnt/usb500 is not yet a permanent fstab mount.
refuse_unless_mounted() {
  local path="$1" label="$2" dir dev mount
  dir="$(dirname "${path}")"
  dev="$(stat -c %d "${dir}" 2>/dev/null || echo missing)"
  if [ "${dev}" = "missing" ]; then
    echo "REFUSING (${label}): ${dir} does not exist — is the disk/share mounted?" >&2
    return 1
  fi
  mount="$(stat -c %m "${dir}" 2>/dev/null || echo unknown)"
  if [ "${mount}" = "/" ] || [ "${mount}" = "${home_mount}" ] || [ "${dev}" = "${home_dev}" ]; then
    echo "REFUSING (${label}): ${dir} is NOT ON A MOUNTED DISK OF ITS OWN — it resolves to" >&2
    echo "          the mount '${mount}' (dev ${dev}), where ${HOME} lives (mount" >&2
    echo "          '${home_mount}', dev ${home_dev}). The disk or share is not mounted, so" >&2
    echo "          this would write the snapshot onto the very filesystem it is backing up" >&2
    echo "          and report success. Mount it first — by UUID in fstab, with nofail." >&2
    return 1
  fi
  return 0
}

refuse_unless_mounted "${ROOT}" "local tier" || exit 1
target_dev="$(stat -c %d "$(dirname "${ROOT}")")"

mkdir -p "${ROOT}"
chmod 700 "${ROOT}" 2>/dev/null || true

SNAPS="${ROOT}/snapshots"
WORK="${SNAPS}/.in-progress"   # the snapshot being built — no date, so nothing links to or keeps it
DISCARD="${SNAPS}/.discard"    # snapshots on their way out, deleted only after the stamp
TODAY="$(date +%F)"

# The ATTEMPT, beside the completion stamp it is compared with. A run the unit's time limit kills
# writes nothing on its way out, so "started after the last completion, and longer ago than any run
# may last" is the one record of a failed night that needs no trap to have run — which is what lets
# the daemon's backup-watch and `rsched postdeploy` say so the morning after (daemon/watches/backup.py)
# instead of three days later.
date -Iseconds > "${ROOT}/.rsched-backup-started"

# D299: WHAT the attempt cost, where a RUN can read it. The stamps above say a night started and
# did not finish; they cannot say whether it missed by a minute or by three hours, nor how much it
# moved — and the remedy the health event printed, the backup unit's journal, is unreachable from
# inside a run's sandbox (no journalctl, no systemctl, no docker there). So each attempt also
# appends ONE JSON line here, in the directory every run already reads. The off-box tier is the one
# that fails (sshfs at one round trip per file over ~167k files), and it already COMPUTES its
# elapsed seconds and rsync's own transferred figure for its stdout — this routes them somewhere
# durable instead of into a journal nobody can open.
#
# Append-only, one line per attempt per tier, and never fatal: a backup must not fail because its
# own bookkeeping could not be written.
ATTEMPTS_FILE="${BACKUP_ATTEMPTS_FILE:-${HOME}/routines/.control/backup-attempts.jsonl}"

# A signal that arrives while a row is being written is HELD until the row stands and its marker is
# closed: handled in between, it would record the same attempt a second time, as killed. The writer
# ignores the signal for the same reason — the unit's stop reaches the whole process group. A
# writer that died leaves the marker open, so a held signal still records the attempt.
RECORDING=""
HELD_SIGNAL=""

record_attempt() {
  # record_attempt <tier> <outcome> <started_epoch> [transferred] [note]
  local tier="$1" outcome="$2" started="$3" transferred="${4:-}" note="${5:-}" now signal
  RECORDING=1
  printf -v now '%(%s)T' -1      # a builtin: a `date` process would die of the signal being held
  write_attempt_row "${tier}" "${outcome}" "$(( now - started ))" "${transferred}" "${note}" \
    && ATTEMPT_IN_FLIGHT_TIER="" && ATTEMPT_IN_FLIGHT_AT="" || true
  RECORDING=""
  if [ -n "${HELD_SIGNAL}" ]; then
    signal="${HELD_SIGNAL}"
    HELD_SIGNAL=""
    on_terminated "${signal}"
  fi
}

# A subshell, so that ignoring the signals ends with the row.
write_attempt_row() (
  trap '' TERM INT
  mkdir -p "$(dirname "${ATTEMPTS_FILE}")" 2>/dev/null || return 0      # nowhere to write any row
  python3 - "$@" "${ATTEMPTS_FILE}" <<'PY' 2>/dev/null
import json, sys, datetime
tier, outcome, elapsed, transferred, note, path = sys.argv[1:7]
row = {"at": datetime.datetime.now().astimezone().isoformat(), "tier": tier,
       "outcome": outcome, "elapsed_s": int(elapsed)}
if transferred:
    row["transferred"] = transferred
if note:
    row["note"] = note
with open(path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(row, sort_keys=True) + "\n")
PY
)

# THE OUTCOME THAT HAPPENS MOST OFTEN IS THE ONE WITH NO RECORD SITE, and the three above are
# all reached by a script that runs to its own end. On this host the off-box tier's usual ending
# is neither: the unit bounds the night with TimeoutStartSec, systemd sends SIGTERM when it
# expires, and bash dies at the rsync without reaching any `record_attempt` line at all. Measured
# 2026-11-24 — `Result=timeout, ExecMainStatus=15`, started 01:13:20, killed 07:13:20, and
# `backup-attempts.jsonl` holding exactly one row for that night: `local complete`. So the record
# D299 exists for was blind to the very failure D299 was filed about, and reading the file alone
# could not tell "the off-box tier was killed at its bound" from "the off-box tier never ran".
#
# A trap fixes it, and it has to be a trap: no amount of checking after rsync returns helps when
# the process is gone. ATTEMPT_IN_FLIGHT_* is the one piece of state it needs — which tier is
# inside its rsync right now, and when that attempt began — set at each attempt's start and
# cleared the moment its own `record_attempt` has run, so the trap writes a row exactly when the
# ordinary sites did not. SIGKILL cannot be trapped; nothing can record that, and the stamps
# remain the evidence for it.
ATTEMPT_IN_FLIGHT_TIER=""
ATTEMPT_IN_FLIGHT_AT=""

# `record_attempt` is `|| true`-guarded throughout and the cleanup cannot change our status, so
# the handler cannot turn a killed night into some other kind of failure. It then re-raises the
# signal with the handler removed, which is what makes the script die OF the signal (exit 143 for
# TERM) rather than exit 0 and report a successful night to systemd.
on_terminated() {
  local signal="$1"
  if [ -n "${RECORDING}" ]; then
    HELD_SIGNAL="${signal}"
    return 0
  fi
  if [ -n "${ATTEMPT_IN_FLIGHT_AT}" ]; then
    record_attempt "${ATTEMPT_IN_FLIGHT_TIER}" killed "${ATTEMPT_IN_FLIGHT_AT}" "" \
                   "SIG${signal} — the attempt was cut short, not finished (the unit's own bound)"
    ATTEMPT_IN_FLIGHT_TIER=""
    ATTEMPT_IN_FLIGHT_AT=""
  fi
  cleanup_runs_exclude_file
  trap - "${signal}"
  kill -"${signal}" "$$"
}
trap 'on_terminated TERM' TERM
trap 'on_terminated INT' INT

LOCAL_STARTED_AT=$(date +%s)
ATTEMPT_IN_FLIGHT_TIER="local"
ATTEMPT_IN_FLIGHT_AT="${LOCAL_STARTED_AT}"

rsched_collect_state_paths
mkdir -p "${SNAPS}"

RSYNC_EXCLUDES=()
for x in "${STATE_EXCLUDES[@]}"; do RSYNC_EXCLUDES+=("--exclude=${x}"); done

# What an interrupted run left behind is never a snapshot and never a base to link against — but
# it is WORK DONE, and on the sshfs share deleting it costs as long as building it did. So a run
# carries on in it rather than starting over, and makes the result exactly what the home holds
# with --delete: a file the home lost since, rsync's own half-written temp files and anything an
# exclude names (--delete-excluded) all go. Only when resuming — a fresh folder holds nothing to
# delete, and listing every new directory again would cost one more round trip each.
# A file the leftover already holds is not transferred again: a link into the base stays one, and
# a file the killed run transferred (it changed since the base) is kept as it stands — the work
# resuming saves. (A plain copy of an UNCHANGED file is swapped for a link into the base; a killed
# run leaves none, since it linked those itself.) An attribute-only change on a linked file
# (a chmod) is applied to the shared inode and so reaches the older snapshot too; a CONTENT change
# never does, because rsync writes a new file and renames it over the old name (never --inplace).
RESUME=()
if [ -d "${WORK}" ]; then RESUME=(--delete --delete-excluded); fi

# Unchanged files link to the newest COMPLETE snapshot — on a rerun, this morning's own.
base="$(snapshot_names | tail -1)"
LINK_DEST=()
if [ -n "${base}" ]; then LINK_DEST=("--link-dest=${SNAPS}/${base}"); fi

echo "snapshot ${HOME} → ${SNAPS}/${TODAY}"
echo "  target device ${target_dev} (home is ${home_dev}) — distinct, good"
echo "  mode: $(stat -c %A "${ROOT}")"
if [ -n "${base}" ]; then
  echo "  files unchanged since ${base} are hard-linked to it, not copied"
else
  echo "  no earlier snapshot — this one is a full copy"
fi
if [ "${#RESUME[@]}" -gt 0 ]; then
  echo "  carrying on in the folder an interrupted run left — what it already holds is not copied again"
fi
# The aged-run list is built here — before any rsync, since it is one of their arguments — but it
# is NOT applied to the LOCAL tier. The operator's two orders compose that way: D235 cuts old run
# directories because every file is an sshfs round trip, and R3204 makes the local disk the first
# tier where that cost does not exist ("the local tier may keep everything"). So the local
# snapshot is COMPLETE, and the list is handed to the off-box mirror alone (mirror_offbox).
collect_aged_runs
# Before the walk, so the snapshot copies packfiles rather than the loose objects they replace.
pack_loose_objects
echo

mkdir -p "${WORK}"
started=$(date +%s)
share_used_before="$(share_used_kb)"   # the other half of the snapshot's cost report (F603)
transferred_kb=0                       # summed from each home's rsync --stats, the honest cost
failed=()
for p in "${STATE_PATHS[@]}"; do
  printf '  %-42s ' "${p}"
  # --relative from the `/./` in the source: rsync sees every file under its HOME-relative name
  # (`git-repos/LLMSecTest_agentic/apps/…`) — the name bundle.sh's tar sees — and recreates the
  # home at that path in the snapshot. That is what makes STATE_EXCLUDES mean the same thing to
  # both consumers. Synced from INSIDE each home, rsync saw only `apps/…`, so every exclude
  # anchored to a workspace matched nothing and the copy carried the bulk the tarball leaves out.
  # No --delete on a fresh folder: it starts EMPTY, so a file an exclude names never reaches it —
  # not even one an older snapshot still holds from before the exclude existed. A folder carried
  # on from an interrupted run is not empty, so there ${RESUME[@]} adds --delete-excluded (rsync
  # protects excluded files on the receiver otherwise, which is how a stale Chrome SingletonLock
  # once survived being excluded from the single mirror).
  # Owner and group are dropped: we are not root, and a NAS export usually cannot represent them
  # anyway — and --link-dest links a file only when every PRESERVED attribute matches, so they
  # could only cost links.
  # --one-file-system is LOAD-BEARING, not tidiness: a routine that binds a remote machine gets
  # its share sshfs-mounted at <routine>/mnt/<name> while it runs (docs/remote-machines.md), and
  # without -x a backup firing at that moment would descend the mount and copy another machine's
  # filesystem into the snapshot. Every state home is on one device, so -x is otherwise invisible.
  # Never --inplace: an update must write a NEW file, because the old one is shared with every
  # earlier snapshot that linked it, and rewriting it in place would rewrite their past.
  # --omit-link-times because the default share is sshfs, where a symlink's times cannot be set:
  # SFTP sets a path's times by following it on the NAS, and rsync failed every such attempt
  # with "failed to set times on <link>: No such file or directory" — exit 23. The two homes
  # holding a symlink (conversations, the LLMSecTest workspace) failed that way night after
  # night, and with them the whole snapshot. The link is copied either way; only its mtime is
  # not, which nothing reads — and since link times are then not compared either, an unchanged
  # link is still hard-linked to the night before.
  rc=0
  out=$(rsync -a -R -x --no-owner --no-group --omit-link-times --stats "${LINK_DEST[@]}" \
             "${RESUME[@]}" "${RSYNC_EXCLUDES[@]}" "${HOME}/./${p}/" "${WORK}/" 2>&1) || rc=$?
  # 24 is "some files vanished before they could be transferred": a file deleted between rsync's
  # listing and its copy — an atomic write's tmp, a LevelDB compaction in chrome-profile. It is
  # the one non-zero exit that still leaves a complete copy of everything that existed throughout,
  # which is all a snapshot of a live instance can be; failing on it would cost the whole night.
  if [ "${rc}" -eq 0 ] || [ "${rc}" -eq 24 ]; then
    xfer=$(echo "${out}" | awk -F': *' '/Number of regular files transferred/ {print $2}')
    sent=$(echo "${out}" | awk -F': *' '/Total transferred file size/ {print $2}')
    # The same figure in KiB, summed across homes: rsync's own answer to "what did this snapshot
    # cost", which replaces the du walk (F603). `sent` is formatted for people ("1,234 bytes"), so
    # the digits are taken from the stats line directly.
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
    # rsync's ERRORS, not its closing stats block — a tail here shows the byte counts and hides
    # the reason, which is the one thing the operator needs. Printed by THIS shell, never by the
    # pipeline that finds them: journald files a line under its unit by the writer's cgroup, and
    # a pipeline's last process has exited before journald looks — so `journalctl -u
    # rsched-backup` showed every FAILED and not one reason (2026-10-01).
    reasons=$(echo "${out}" | grep -E '^rsync|^IO error|cannot ' | head -8 || true)
    while IFS= read -r line; do
      if [ -n "${line}" ]; then printf '      %s\n' "${line}"; fi
    done <<<"${reasons}"
  fi
done

elapsed=$(( $(date +%s) - started ))
echo

# A failed home keeps the folder under its temporary name — it is never a snapshot, and the next
# run carries on in it instead of copying every home that DID succeed over again.
if [ ${#failed[@]} -gt 0 ]; then
  echo "INCOMPLETE — these homes did not copy: ${failed[*]}" >&2
  echo "             no snapshot was kept and latest is unchanged   elapsed: ${elapsed}s" >&2
  exit 1
fi

# A live instance is not quiescent: chrome-profile is a LevelDB store the sidecar rewrites
# continuously, so its copy may be torn and restore as a signed-out browser. Nothing else here
# is written in a way a torn copy breaks — routine repos autocommit, and run logs are
# append-only JSONL. Say so rather than implying the snapshot is consistent.
if [ -e "${HOME}/chrome-profile" ]; then
  echo "note: chrome-profile was copied live and may be torn. For a consistent copy of the"
  echo "      browser sessions (a rerun refreshes today's snapshot):"
  echo "      docker compose stop chrome && deploy/backup.sh && docker compose start chrome"
  echo
fi

# Complete — only now does the folder take a date for a name. On a rerun the same day the
# earlier snapshot steps aside first (a directory cannot be renamed over a non-empty one) and
# is deleted with the rest of DISCARD at the very end.
if [ -e "${SNAPS}/${TODAY}" ]; then discard "${TODAY}"; fi
mv -T "${WORK}" "${SNAPS}/${TODAY}"
point_latest_at "${TODAY}"
date -Iseconds > "${ROOT}/.rsched-backup-completed"
record_attempt local complete "${LOCAL_STARTED_AT}"
# This tier has its row now, so a signal arriving later must not write a second one for it.
ATTEMPT_IN_FLIGHT_TIER=""
ATTEMPT_IN_FLIGHT_AT=""

# What the snapshot cost the share — rsync's OWN figure, and the share's used space as the check
# on it. This used to be a `du -sh prev today`, counting a hard-linked file once per invocation so
# the second figure was "what the previous snapshot does not already hold". On the default share
# that figure is a nightly false alarm: /mnt/sshd_volume1 is fuse.sshfs, which hands every path a
# SYNTHETIC inode, so du cannot tell a hard link from a copy and counts every linked file again —
# it printed "14G new on the share" for a night rsync transferred ~1.7 GB while the share's used
# space moved 539G → 540G, and it cost ~7 minutes of stat calls over the network to do it
# (measured 2026-10-01, F603).
#
# So: rsync already told us what it sent (summed from the per-home --stats above), and `df` tells
# us what the share actually lost. The ALARM the du line existed for survives in the comparison,
# and is now the stronger test: if the share ever stopped hard-linking, rsync's transfer would stay
# small while the df delta grew to the size of a FULL copy. A delta far above the transfer is that
# fault; a delta at or below it is a working snapshot (below is normal — the share has other
# writers and its own bookkeeping moves either way).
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

prune_snapshots
empty_discard

# ---- the OFF-BOX tier (R3204 step 2) ---------------------------------------------------------
# The local snapshot is COMPLETE and STAMPED by the time this runs, and that order is the whole
# point: a disk in this box does not survive losing the box, so the NAS copy matters — but it is
# sshfs at one round trip per file, which is why nothing completed for four days when it was the
# only tier. So it runs here, after everything that makes the local snapshot real, and its
# slowness or failure can neither fail nor delay it: this block never exits non-zero.
#
# It mirrors the newest LOCAL snapshot rather than re-walking $HOME — the local disk is the fast
# reader, the homes are not read twice, and the two tiers can never disagree about what the
# snapshot contained. D235's run-age exclusion applies HERE (the off-box tier is the one whose
# per-file cost is the problem); the local tier keeps every run directory, as the operator chose.
# ────────────────────────────────────────────────────────────────────────────────────────────
# THE OFF-BOX TIER OVER SSH (D320, the operator's answer to F830/R3978 verbatim: "run rsync over
# ssh to the NAS (rsync daemon or `rsync -e ssh` to a shell there) instead of writing to the
# sshfs mount, so one session does the work instead of one round trip per file").
#
# WHAT WAS ACTUALLY WRONG, measured 2026-12-06: the off-box tier ALREADY went over ssh — the NAS
# is mounted by root as fuse.sshfs at /mnt/sshd_volume1 and DEFAULT_MIRROR_ROOT points inside it.
# Every ${MIRROR_ROOT} operation below only LOOKS local because FUSE makes it look local: each
# stat, mkdir, rename and unlink is its own SFTP round trip. The spread of the recent nights
# (21,385 s killed · 15,742 s complete · 21,394 s killed · 6,187 s complete · 5,511 s on
# 2026-12-06) is that per-file cost, which is why a healthy night is no evidence the problem is
# gone. So this is not a new transport — it is the SAME transport with the round trips removed.
#
# THE SIZE OF IT, measured 2026-12-06 over the SAME real directory — one routine's tree inside
# the live off-box snapshot, 1,563 files — from the host, as the identity the backup runs as:
#   walking it through the FUSE mount   20.85 s
#   walking it in ONE ssh session        0.42 s
# A 49x difference on identical data, and the night walks ~167k files. That ratio is the whole
# case for this function; it is not an estimate.
#
# THE SHAPE: every DECISION stays on this host and only FILE OPERATIONS cross the wire.
#   1. one ssh session prepares the far end and reports what it holds (its mount, its snapshots);
#   2. one rsync session moves the delta, with --link-dest evaluated BY THE RECEIVER against a
#      remote path — measured on the NAS: the linked file shares its inode, so a snapshot still
#      costs only what changed;
#   3. one ssh session promotes `.in-progress` to its date, repoints `latest` and stamps;
#   4. retention runs HERE — `prune_snapshots`, the same function and the same KEEP_DAILY /
#      KEEP_WEEKLY policy as the local tier, through SNAPSHOT_LISTER/DISCARD_IMPL — and one last
#      ssh session deletes what it chose. One implementation of the policy, two transports.
#
# WHAT THE FAR END IS, measured rather than assumed (MyCloud EX2 Ultra, 2026-12-06):
#   · the shell is BUSYBOX sh 1.30.1, and its `mv` has NO `-T`. Worse than absent: `mv -f
#     .latest.new latest` where `latest` is a symlink to a directory FOLLOWS it — `latest` keeps
#     pointing where it did and the new link lands INSIDE the snapshot it names, which is the one
#     place this script says never to write (snapshot files are hard-linked across every
#     snapshot that holds them). So `latest` is repointed with `ln -sfn`, verified there, and the
#     rename-over-a-link trick of `point_latest_at` is NOT portable to this end.
#   · `stat -c %m` is unsupported (it prints a literal "m"), so the mount guard asks `df -P`
#     for the mount instead — the same question, the portable spelling.
#   · rsync is 3.x (protocol 31), flock and python3 exist, `date -Iseconds` and globbing work.
#   · the account is uid 0 there, so the far end can write the root 700 as this script intends.
#
# THE ONE PROPERTY THIS GIVES UP, stated because it is a real loss: `point_latest_at` renames a
# fresh link over the old one so a reader never finds `latest` missing. Busybox cannot do that,
# so the remote repoint is `ln -sfn` — unlink then symlink, with a window of microseconds in
# which `latest` does not exist. A reader that catches it sees a missing link, never a wrong one.
#
# Unset MIRROR_SSH and nothing here runs: the FUSE path below is untouched, which is what the
# tier falls back to and what every existing test still exercises.
MIRROR_SSH="${MIRROR_SSH:-${RSCHED_MIRROR_SSH:-}}"
#: The identity. The backup runs as `mark` and the NAS key had to be installed for it
#: (the operator, 2026-12-06); empty uses ssh's own default identity/agent.
MIRROR_SSH_KEY="${MIRROR_SSH_KEY:-${RSCHED_MIRROR_SSH_KEY:-}}"
#: THE FAR END'S OWN PATH, and it is a SECOND variable deliberately — this was a defect in the
#: first draft of this function, found before it shipped. `readmodels/backup_state.backup_roots`
#: reads `RSCHED_MIRROR` and stats that path ON THIS HOST to judge whether the off-box tier is
#: stale; a root it cannot see at all reports UNKNOWN for that tier, never stale. So pointing
#: `MIRROR_ROOT` at the NAS's own `/mnt/HD/...` would have blinded the watch permanently — the
#: nineteen-night silence F602 is about, re-created by a transport change. `MIRROR_ROOT`
#: therefore keeps its one meaning (the path THIS host reads the tier's stamps at, through the
#: existing share) and this names the same directory as the far end spells it. The two are two
#: views of ONE directory — /mnt/sshd_volume1/rsched-backup is the sshfs view of the NAS's
#: /mnt/HD/HD_a2/Important/rsched-backup — which is what keeps the watch, the stamps and the
#: snapshots consistent while the bytes stop going through FUSE. Unset, it falls back to
#: MIRROR_ROOT, for a far end that spells the path the same way.
MIRROR_SSH_ROOT="${MIRROR_SSH_ROOT:-${RSCHED_MIRROR_SSH_ROOT:-}}"
#: BatchMode so a key problem FAILS instead of waiting for a password nobody can type; the
#: keepalives because one rsync session now carries hours of work.
MIRROR_SSH_OPTS="${MIRROR_SSH_OPTS:--o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=30 -o ServerAliveCountMax=10}"

SSH_ARGV=()
offbox_ssh_init() {
  SSH_ARGV=(ssh)
  # word-split deliberately: MIRROR_SSH_OPTS is a list of ssh flags, not one argument
  # shellcheck disable=SC2206
  SSH_ARGV+=(${MIRROR_SSH_OPTS})
  if [ -n "${MIRROR_SSH_KEY}" ]; then SSH_ARGV+=(-i "${MIRROR_SSH_KEY}"); fi
}

# The remote end runs a script on STDIN (`sh -s --`), never a command line built by string
# concatenation: the far shell is busybox sh, and a path with a space in it would otherwise be
# two arguments. Each step below is one session.
offbox_sh() { "${SSH_ARGV[@]}" "${MIRROR_SSH}" sh -s -- "$@"; }

# Step 1. Prepare and REPORT: the mount the root lives on, then the snapshots it already holds.
# The mount guard is the remote half of refuse_unless_mounted — a share that is not mounted
# resolves to "/" there, and a snapshot landing on a NAS's root filesystem is the same mistake
# the local tier refuses. It prints MOUNT first, so a refusal can say what it saw.
offbox_remote_prepare() {
  offbox_sh "$1" <<'REMOTE'
root="$1"
dir=$(dirname "${root}")
mkdir -p "${dir}" 2>/dev/null || true
mount=$(df -P "${dir}" 2>/dev/null | awk 'NR==2 {print $6}')
printf 'MOUNT %s\n' "${mount:-unknown}"
[ -n "${mount}" ] && [ "${mount}" != "/" ] || exit 3
mkdir -p "${root}/snapshots" || exit 4
chmod 700 "${root}" 2>/dev/null || true
for d in "${root}"/snapshots/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]; do
  [ -d "${d}" ] && printf 'SNAP %s\n' "${d##*/}"
done
date -Iseconds > "${root}/.rsched-backup-started" 2>/dev/null || true
exit 0
REMOTE
}

# Step 3. Promote, repoint, stamp — the sequence the local tier does with `mv -T` and
# `point_latest_at`, in the spelling busybox actually supports (see the measurement above).
# Every rename has its destination REMOVED first, because `mv` without `-T` would otherwise move
# the source INTO an existing directory of that name.
offbox_remote_promote() {
  offbox_sh "$1" "$2" <<'REMOTE'
root="$1"; day="$2"
snaps="${root}/snapshots"
[ -d "${snaps}/.in-progress" ] || { echo "nothing to promote: ${snaps}/.in-progress" >&2; exit 5; }
if [ -e "${snaps}/${day}" ]; then
  rm -rf "${snaps}/.discard-${day}" 2>/dev/null || true
  mv "${snaps}/${day}" "${snaps}/.discard-${day}" || exit 6
fi
mv "${snaps}/.in-progress" "${snaps}/${day}" || exit 6
rm -rf "${snaps}/.discard-${day}" 2>/dev/null || true
ln -sfn "snapshots/${day}" "${root}/latest" || exit 7
date -Iseconds > "${root}/.rsched-backup-completed" || exit 8
exit 0
REMOTE
}

# Step 4's act. The NAMES come from prune_snapshots here; this only deletes, and only names that
# are dates — a far-end `rm -rf` is the one operation in this script that must never take a path
# it was not handed deliberately.
offbox_remote_delete() {
  local root="$1"; shift
  offbox_sh "${root}" "$@" <<'REMOTE'
root="$1"; shift
snaps="${root}/snapshots"
for name in "$@"; do
  [ -n "${name}" ] || continue
  case "${name}" in
    [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) ;;
    *) echo "refusing to delete a name that is not a snapshot date: ${name}" >&2; continue ;;
  esac
  rm -rf "${snaps}/${name}"
done
exit 0
REMOTE
}

# What prune_snapshots reads and writes when it is deciding for the FAR end: the listing comes
# from step 1 (already paid for) and a chosen deletion is queued, not executed, so the policy
# costs no round trips and the deletes are one session at the end.
OFFBOX_SNAPSHOT_CACHE=""
OFFBOX_PENDING_DISCARD=()
offbox_lister() { printf '%s\n' "${OFFBOX_SNAPSHOT_CACHE}" | sed '/^[[:space:]]*$/d' | LC_ALL=C sort; }
offbox_discard() { OFFBOX_PENDING_DISCARD+=("$1"); }

mirror_offbox_ssh() {
  local root="$1" newest="$2" rc=0 out started_at elapsed prepared mount base rsh sent
  offbox_ssh_init
  started_at=$(date +%s)
  # The marker goes up BEFORE the first far-end contact, as the local tier's does: the prepare
  # step is an ssh round trip that stamps the far end, so a kill between the stamp and a marker
  # set afterwards left the trap with nothing to record and the night with no off-box row at
  # all. Every exit below clears it, and the refusal path records its own attempt.
  ATTEMPT_IN_FLIGHT_TIER="offbox"
  ATTEMPT_IN_FLIGHT_AT="${started_at}"
  prepared=""
  if ! prepared="$(offbox_remote_prepare "${root}" 2>&1)"; then
    mount="$(printf '%s\n' "${prepared}" | awk '/^MOUNT/ {print $2; exit}')"
    echo "REFUSING (off-box tier over ssh): ${MIRROR_SSH}:${root} is not usable — its parent" >&2
    echo "          resolves to the mount '${mount:-unknown}' there (a share that is not" >&2
    echo "          mounted resolves to '/', and a snapshot may never land on a root disk)." >&2
    printf '%s\n' "${prepared}" | grep -v '^MOUNT ' | head -4 | sed 's/^/      /' >&2
    record_attempt offbox refused "${started_at}" "" \
                   "${MIRROR_SSH}:${root} refused (remote mount ${mount:-unknown})"
    ATTEMPT_IN_FLIGHT_TIER=""
    ATTEMPT_IN_FLIGHT_AT=""
    return 1
  fi
  base="$(printf '%s\n' "${prepared}" | awk '/^SNAP/ {print $2}' | LC_ALL=C sort | tail -1)"
  local link=()
  if [ -n "${base}" ] && [ "${base}" != "${newest}" ]; then
    # Absolute and REMOTE: --link-dest is read by the receiver, against its own filesystem.
    link=("--link-dest=${root}/snapshots/${base}/")
  fi
  if [ "${base}" = "${newest}" ]; then
    echo "  off-box already holds ${newest} — refreshing it in place"
  fi
  local excludes=()
  if [ -n "${RUNS_EXCLUDE_FILE}" ]; then
    excludes+=("--exclude-from=${RUNS_EXCLUDE_FILE}")
  fi
  local x
  for x in "${OFFBOX_EXCLUDES[@]}"; do excludes+=("--exclude=${x}"); done
  rsh="ssh ${MIRROR_SSH_OPTS}"
  if [ -n "${MIRROR_SSH_KEY}" ]; then rsh="${rsh} -i ${MIRROR_SSH_KEY}"; fi
  out=$(rsync -a --delete --delete-excluded --omit-link-times --stats -e "${rsh}" \
             "${link[@]}" "${excludes[@]}" "${SNAPS}/${newest}/" \
             "${MIRROR_SSH}:${root}/snapshots/.in-progress/" 2>&1) || rc=$?
  if [ "${rc}" -ne 0 ] && [ "${rc}" -ne 24 ]; then
    echo "OFF-BOX MIRROR FAILED (rsync ${rc} over ssh) — the LOCAL snapshot ${newest} is" >&2
    echo "                     complete and unaffected; only the off-box copy is behind." >&2
    echo "${out}" | grep -E '^rsync|^IO error|cannot |Permission denied' | head -6 | sed 's/^/      /' >&2
    record_attempt offbox "failed" "${started_at}" "" "rsync exit ${rc} over ssh to ${MIRROR_SSH}"
    ATTEMPT_IN_FLIGHT_TIER=""
    ATTEMPT_IN_FLIGHT_AT=""
    return 1
  fi
  if ! offbox_remote_promote "${root}" "${newest}"; then
    echo "OFF-BOX PROMOTION FAILED — the bytes are on ${MIRROR_SSH} under snapshots/.in-progress" >&2
    echo "                     and the next run resumes into it; no dated snapshot was moved." >&2
    record_attempt offbox "failed" "${started_at}" "" "remote promotion of ${newest} failed"
    ATTEMPT_IN_FLIGHT_TIER=""
    ATTEMPT_IN_FLIGHT_AT=""
    return 1
  fi
  elapsed=$(( $(date +%s) - started_at ))
  sent=$(echo "${out}" | awk -F': *' '/Total transferred file size/ {print $2}')
  echo "  off-box ${MIRROR_SSH}:${root}: ${newest} mirrored over ssh (${sent:-0})   elapsed: ${elapsed}s"
  record_attempt offbox complete "${started_at}" "${sent:-}"
  ATTEMPT_IN_FLIGHT_TIER=""
  ATTEMPT_IN_FLIGHT_AT=""
  # Retention: the LOCAL policy, deciding for the far end off the listing step 1 already paid
  # for, then one session to delete. `prune_snapshots` is called with the far end's numbers
  # rather than copied — KEEP_DAILY/KEEP_WEEKLY can never mean two different things per tier.
  OFFBOX_SNAPSHOT_CACHE="$(printf '%s\n%s\n' \
      "$(printf '%s\n' "${prepared}" | awk '/^SNAP/ {print $2}')" "${newest}" \
      | sed '/^[[:space:]]*$/d' | LC_ALL=C sort -u)"
  OFFBOX_PENDING_DISCARD=()
  ROOT="${root}" SNAPS="${root}/snapshots" SNAPSHOT_LISTER=offbox_lister \
    DISCARD_IMPL=offbox_discard prune_snapshots
  if [ "${#OFFBOX_PENDING_DISCARD[@]}" -gt 0 ]; then
    offbox_remote_delete "${root}" "${OFFBOX_PENDING_DISCARD[@]}" \
      || echo "  off-box retention: the delete session failed; the snapshots stay until the next run" >&2
  fi
  return 0
}

mirror_offbox() {
  local root="$1" newest="$2" rc=0 out started_at elapsed
  # Touch-then-guard, exactly as the local tier does: a direct autofs mount only attaches on
  # access, so the share has to be reached before anything can be learnt about it — and the
  # guard is what catches the case where that access created a plain directory instead.
  mkdir -p "$(dirname "${root}")" 2>/dev/null || true
  ls "$(dirname "${root}")" >/dev/null 2>&1 || true
  # A REFUSED target is a failed attempt and needs its own row: without one the record reads the
  # same as a night where this tier never ran, which is the distinction D299 was filed to make.
  # It is recorded before the return rather than by the caller, because this is the only place
  # that knows WHY the tier produced nothing.
  if ! refuse_unless_mounted "${root}" "off-box tier"; then
    record_attempt offbox refused "$(date +%s)" "" "${root} is not on a mounted disk of its own"
    return 1
  fi
  mkdir -p "${root}"
  chmod 700 "${root}" 2>/dev/null || true
  local snaps="${root}/snapshots" base
  mkdir -p "${snaps}"
  base="$(ROOT="${root}" SNAPS="${snaps}" snapshot_names | tail -1)"
  local link=()
  if [ -n "${base}" ] && [ "${base}" != "${newest}" ]; then
    link=("--link-dest=${snaps}/${base}")
  fi
  if [ "${base}" = "${newest}" ]; then
    echo "  off-box already holds ${newest} — refreshing it in place"
  fi
  started_at=$(date +%s)
  # From here to one of this function's two record sites, a SIGTERM belongs to THIS tier — which
  # on this host is how most nights end (the unit's TimeoutStartSec expires inside this rsync).
  # Set BEFORE the stamp, so an attempt the stamp shows as started is never killed without a row.
  ATTEMPT_IN_FLIGHT_TIER="offbox"
  ATTEMPT_IN_FLIGHT_AT="${started_at}"
  date -Iseconds > "${root}/.rsched-backup-started" 2>/dev/null || true
  local excludes=()
  if [ -n "${RUNS_EXCLUDE_FILE}" ]; then
    # The paths in the list are HOME-relative, which is also how they sit inside a snapshot.
    excludes+=("--exclude-from=${RUNS_EXCLUDE_FILE}")
  fi
  # What the off-box tier leaves out and the local tier keeps (OFFBOX_EXCLUDES, measured above).
  # Same HOME-relative reading: the snapshot reproduces the home at its own paths.
  local x
  for x in "${OFFBOX_EXCLUDES[@]}"; do excludes+=("--exclude=${x}"); done
  out=$(rsync -a --delete --delete-excluded --omit-link-times --stats "${link[@]}" \
             "${excludes[@]}" "${SNAPS}/${newest}/" "${snaps}/.in-progress/" 2>&1) || rc=$?
  if [ "${rc}" -ne 0 ] && [ "${rc}" -ne 24 ]; then
    echo "OFF-BOX MIRROR FAILED (rsync ${rc}) — the LOCAL snapshot ${newest} is complete and" >&2
    echo "                     unaffected; only the off-box copy is behind." >&2
    echo "${out}" | grep -E '^rsync|^IO error|cannot ' | head -6 | sed 's/^/      /' >&2
    record_attempt offbox "failed" "${started_at}" "" "rsync exit ${rc}"
    ATTEMPT_IN_FLIGHT_TIER=""
    ATTEMPT_IN_FLIGHT_AT=""
    return 1
  fi
  if [ -e "${snaps}/${newest}" ]; then
    rm -rf "${snaps}/.discard-${newest}" 2>/dev/null || true
    mv -T "${snaps}/${newest}" "${snaps}/.discard-${newest}" 2>/dev/null || true
  fi
  mv -T "${snaps}/.in-progress" "${snaps}/${newest}"
  rm -rf "${snaps}/.discard-${newest}" 2>/dev/null || true
  (cd "${root}" && ln -sfn "snapshots/${newest}" .latest.new && mv -T .latest.new latest)
  date -Iseconds > "${root}/.rsched-backup-completed"
  elapsed=$(( $(date +%s) - started_at ))
  local sent
  sent=$(echo "${out}" | awk -F': *' '/Total transferred file size/ {print $2}')
  echo "  off-box ${root}: ${newest} mirrored (${sent:-0})   elapsed: ${elapsed}s"
  record_attempt offbox complete "${started_at}" "${sent:-}"
  ATTEMPT_IN_FLIGHT_TIER=""
  ATTEMPT_IN_FLIGHT_AT=""
  ROOT="${root}" SNAPS="${snaps}" DISCARD="${snaps}/.discard" prune_snapshots
  return 0
}

# MIRROR_ROOT, or the unit's own RSCHED_MIRROR (its name since the single-mirror era, kept so an
# existing host drop-in still points where it did), or the default. One name reaches all three
# readers — this script, rsched-backup.service and readmodels/backup_state — so a host that moved its
# off-box share moves it once. An EXPLICIT empty MIRROR_ROOT means "local tier only" and is
# honoured as written, which is why this tests `${MIRROR_ROOT+set}` rather than its emptiness.
if [ -z "${MIRROR_ROOT+set}" ]; then
  MIRROR_ROOT="${RSCHED_MIRROR:-${DEFAULT_MIRROR_ROOT}}"
fi
if [ -z "${MIRROR_ROOT}" ] || [ "${MIRROR_ROOT}" = "${ROOT}" ]; then
  echo "off-box mirror: not configured (MIRROR_ROOT empty) — local tier only"
elif [ "${SKIP_OFFBOX:-0}" != "0" ]; then
  echo "off-box mirror: skipped (SKIP_OFFBOX=${SKIP_OFFBOX})"
elif [ -n "${MIRROR_SSH}" ]; then
  # D320: one ssh session instead of one FUSE round trip per file. The REMOTE path is
  # MIRROR_SSH_ROOT (falling back to MIRROR_ROOT when the far end spells it the same way);
  # MIRROR_ROOT keeps naming this host's view of that same directory, which is what
  # `readmodels/backup_state` stats to judge the tier — see MIRROR_SSH_ROOT above for why those are
  # deliberately two variables and not one.
  echo "off-box mirror → ${MIRROR_SSH}:${MIRROR_SSH_ROOT:-${MIRROR_ROOT}} (rsync over ssh)"
  mirror_offbox_ssh "${MIRROR_SSH_ROOT:-${MIRROR_ROOT}}" "${TODAY}" || true
else
  echo "off-box mirror → ${MIRROR_ROOT}"
  mirror_offbox "${MIRROR_ROOT}" "${TODAY}" || true
fi

echo "done."
