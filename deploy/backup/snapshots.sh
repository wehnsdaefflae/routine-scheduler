# shellcheck shell=bash
# A backup root and the dated snapshots in it, on any filesystem this host can write:
#   <root>/snapshots/<YYYY-MM-DD>   the complete snapshots
#   <root>/snapshots/.in-progress   the one being built; it has no date, so nothing links against
#                                   it, restores from it or counts it
#   <root>/snapshots/.discard/      snapshots on their way out
#   <root>/latest                   a link to the newest complete one
# Sourced by deploy/backup.sh.

KEEP_DAILY=14
KEEP_WEEKLY=8

# An autofs mount attaches only on access, so a root's parent is touched before it is judged.
reach_parent_of() {
  mkdir -p "$(dirname "$1")" 2>/dev/null || true
  ls "$(dirname "$1")" >/dev/null 2>&1 || true
}

# refuse_unless_mounted <root> <label> — fail, saying why, unless the root's parent is on a mounted
# filesystem apart from / and from $HOME's. An unplugged disk leaves an ordinary empty directory
# behind, and a snapshot landing there would fill the root disk and report success.
# `stat -c %m` rather than `mountpoint`, which would miss a root nested deeper in the mount.
refuse_unless_mounted() {
  local label="$2" dir dev mount home_dev home_mount
  home_dev="$(stat -c %d "${HOME}")"
  home_mount="$(stat -c %m "${HOME}" 2>/dev/null || echo /)"
  dir="$(dirname "$1")"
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

# snapshot_names <root> — the complete snapshots, oldest first.
snapshot_names() {
  local dir
  for dir in "$1"/snapshots/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]; do
    if [ -d "${dir}" ]; then printf '%s\n' "${dir##*/}"; fi
  done | LC_ALL=C sort
}

# discard <root> <name> — take a snapshot out of every reader's sight now, by a rename; the delete
# is left to `empty_discard`. A folder rather than one name, so a second discard need not wait.
discard() {
  mkdir -p "$1/snapshots/.discard" && mv -T "$1/snapshots/$2" "$1/snapshots/.discard/$2.$$"
}

# empty_discard <root> — the slow part of every deletion, one round trip per file on a share. It
# runs last, after the completion stamp: cut short there, it costs nothing.
empty_discard() { rm -rf "${1:?}/snapshots/.discard"; }

# promote_snapshot <root> <day> — the finished `.in-progress` takes its date, `latest` names it and
# the root is stamped complete, in that order and stopping at the first step that fails. A snapshot
# the same day already took steps aside first, since a directory cannot be renamed over a full one.
# `latest` moves by a rename, so a reader never finds it missing.
promote_snapshot() {
  local root="$1" day="$2"
  { [ ! -e "${root}/snapshots/${day}" ] || discard "${root}" "${day}"; } \
    && mv -T "${root}/snapshots/.in-progress" "${root}/snapshots/${day}" \
    && ln -sfn "snapshots/${day}" "${root}/.latest.new" \
    && mv -Tf "${root}/.latest.new" "${root}/latest" \
    && date -Iseconds > "${root}/.rsched-backup-completed"
}

# choose_expired <today> — read snapshot names on stdin, oldest first, and set EXPIRED to those
# retention drops: all but the KEEP_DAILY newest and the newest of each of the KEEP_WEEKLY most
# recent ISO weeks among the older ones. Weeks that HOLD a snapshot, so nights the host was down
# cost no depth. Never <today>, whatever a clock set back makes of the order. It only decides, so
# one policy serves a tier whose snapshots this host cannot delete itself.
EXPIRED=()
choose_expired() {
  local today="$1" names name i week seen="" daily=0 weekly=0
  EXPIRED=()
  mapfile -t names
  for (( i = ${#names[@]} - 1; i >= 0; i-- )); do
    name="${names[i]}"
    if [ "${daily}" -lt "${KEEP_DAILY}" ]; then daily=$(( daily + 1 )); continue; fi
    # UTC: a local midnight that daylight saving skips is not a date GNU date will parse
    week="$(date -u -d "${name}" +%G-W%V 2>/dev/null)" || continue   # not a real date: left be
    if [ "${week}" != "${seen}" ]; then
      seen="${week}"
      if [ "${weekly}" -lt "${KEEP_WEEKLY}" ]; then weekly=$(( weekly + 1 )); continue; fi
    fi
    if [ "${name}" != "${today}" ]; then EXPIRED+=("${name}"); fi
  done
  echo "retention: ${daily} daily + ${weekly} weekly kept, ${#EXPIRED[@]} pruned${EXPIRED[*]:+: ${EXPIRED[*]}}"
}

# prune_snapshots <root> <today> — retention for a root this host writes itself. Call it only once
# a snapshot completed: a failed night deletes nothing.
prune_snapshots() {
  local root="$1" name
  choose_expired "$2" < <(snapshot_names "${root}")
  for name in "${EXPIRED[@]}"; do discard "${root}" "${name}"; done
  empty_discard "${root}"
}
