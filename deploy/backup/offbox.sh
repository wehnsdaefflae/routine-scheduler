# shellcheck shell=bash
# The OFF-BOX tier: the newest local snapshot, mirrored to another machine. Sourced by
# deploy/backup.sh and run after the local snapshot is complete and stamped, so nothing here can
# fail or delay it. It reads the LOCAL SNAPSHOT, never the homes, so the tiers cannot disagree.
#
# Two transports, one meaning:
#   mirror_offbox_share   writes a mounted share; on sshfs each stat, link and rename is a round trip
#   mirror_offbox_ssh     one rsync session, and one ssh session each to prepare, promote and prune
# Both call `begin_attempt` before anything else, so a night killed anywhere in here is recorded.

# What this tier leaves out beside the aged runs: caches of many files that regenerate. The local
# tier carries them, and so does bundle.sh, which is why they are not in STATE_EXCLUDES.
OFFBOX_EXCLUDES=(
  '.libreoffice'
  'routines/*/.secrets'
)

# user@host of the far end; empty mirrors through the mounted share instead.
MIRROR_SSH="${MIRROR_SSH:-${RSCHED_MIRROR_SSH:-}}"
# The identity file; empty leaves the choice to ssh.
MIRROR_SSH_KEY="${MIRROR_SSH_KEY:-${RSCHED_MIRROR_SSH_KEY:-}}"
# The backup root as the FAR END spells it, falling back to MIRROR_ROOT. Two variables for one
# directory: MIRROR_ROOT stays this host's view of it, which readmodels/backup_state stats to judge
# whether the tier is stale.
MIRROR_SSH_ROOT="${MIRROR_SSH_ROOT:-${RSCHED_MIRROR_SSH_ROOT:-}}"
# BatchMode, so a key problem fails instead of waiting for a password; keepalives, because one
# session may carry hours of work.
MIRROR_SSH_OPTS="${MIRROR_SSH_OPTS:--o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=30 -o ServerAliveCountMax=10}"

# offbox_transfer <day> <link base, or empty> <destination> [rsync option…] — bring the
# destination to the local snapshot minus this tier's excludes. Sets OFFBOX_OUTPUT and returns
# rsync's exit code, with 24 (files vanished mid-copy) as success. The copy has no time limit of
# its own: it ends when nothing moved for STALL_S, which is exit 30.
OFFBOX_OUTPUT=""
offbox_transfer() {
  local day="$1" link_base="$2" destination="$3" rc=0 pattern options=()
  shift 3
  if [ -n "${link_base}" ]; then options+=("--link-dest=${link_base}"); fi
  if [ -n "${RUNS_EXCLUDE_FILE}" ]; then options+=("--exclude-from=${RUNS_EXCLUDE_FILE}"); fi
  for pattern in "${OFFBOX_EXCLUDES[@]}"; do options+=("--exclude=${pattern}"); done
  copy_begins
  OFFBOX_OUTPUT=$(rsync -a --delete --delete-excluded --omit-link-times --stats \
                        "--timeout=${STALL_S}" "$@" \
                        "${options[@]}" "${SNAPS}/${day}/" "${destination}/" 2>&1) || rc=$?
  copy_ends
  if [ "${rc}" -eq 24 ]; then rc=0; fi
  return "${rc}"
}

offbox_bytes_sent() { awk -F': *' '/Total transferred file size/ {print $2}' <<<"${OFFBOX_OUTPUT}"; }

# ---- through a mounted share -----------------------------------------------------------------

# mirror_offbox_share <root> <day>
mirror_offbox_share() {
  local root="$1" day="$2" rc=0 base sent
  begin_attempt offbox
  reach_parent_of "${root}"
  if ! refuse_unless_mounted "${root}" "off-box tier"; then
    end_attempt refused "" "${root} is not on a mounted disk of its own"
    return 1
  fi
  mkdir -p "${root}/snapshots"
  chmod 700 "${root}" 2>/dev/null || true
  date -Iseconds > "${root}/.rsched-backup-started" 2>/dev/null || true
  base="$(snapshot_names "${root}" | tail -1)"
  if [ "${base}" = "${day}" ]; then echo "  off-box already holds ${day} — refreshing it"; fi
  offbox_transfer "${day}" "${base:+${root}/snapshots/${base}}" "${root}/snapshots/.in-progress" \
    || rc=$?
  if [ "${rc}" -ne 0 ]; then
    echo "OFF-BOX MIRROR FAILED (rsync ${rc}) — the LOCAL snapshot ${day} is complete and" >&2
    echo "                     unaffected; only the off-box copy is behind." >&2
    keep_rsync_said offbox "${root}" "${rc}" "${OFFBOX_OUTPUT}"
    end_attempt failed "" "$(said_note "$(rsync_exit_words "${rc}")")"
    return 1
  fi
  if ! promote_snapshot "${root}" "${day}"; then
    echo "OFF-BOX PROMOTION FAILED — the copy of ${day} under ${root}/snapshots was not completed;" >&2
    echo "                     the LOCAL snapshot is unaffected." >&2
    end_attempt failed "" "promotion of ${day} failed"
    return 1
  fi
  sent="$(offbox_bytes_sent)"
  echo "  off-box ${root}: ${day} mirrored (${sent:-0})   elapsed: $(( $(date +%s) - ATTEMPT_STARTED ))s"
  end_attempt complete "${sent}"
  prune_snapshots "${root}" "${day}"
}

# ---- over ssh --------------------------------------------------------------------------------
# Every decision is taken on this host; only file operations cross the wire. The far end's shell is
# busybox, which shapes the three scripts below:
#   · its `mv` has no -T, and moves INTO an existing directory or a link to one — so each rename
#     has its destination removed first, and `latest` is repointed with `ln -sfn`. That leaves an
#     instant without `latest`; a reader sees a missing link, never a wrong one.
#   · its `stat` has no %m, so the mount check asks `df -P`.

SSH_ARGV=()
offbox_ssh_init() {
  # word-split deliberately: MIRROR_SSH_OPTS is a list of ssh flags, not one argument
  # shellcheck disable=SC2206
  SSH_ARGV=(ssh ${MIRROR_SSH_OPTS})
  if [ -n "${MIRROR_SSH_KEY}" ]; then SSH_ARGV+=(-i "${MIRROR_SSH_KEY}"); fi
}

# offbox_sh <argument…> — run the script on stdin at the far end, one session. On stdin, never as a
# command line built by concatenation.
offbox_sh() { "${SSH_ARGV[@]}" "${MIRROR_SSH}" sh -s -- "$@"; }

# offbox_remote_prepare <root> — the far half of `refuse_unless_mounted`, then the attempt's stamp.
# Prints `MOUNT <mount>` first, so a refusal can say what it saw, and `SNAP <name>` per snapshot.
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

# offbox_remote_promote <root> <day> — `promote_snapshot`, in the far shell's spelling.
offbox_remote_promote() {
  offbox_sh "$1" "$2" <<'REMOTE'
root="$1"; day="$2"
snaps="${root}/snapshots"
[ -d "${snaps}/.in-progress" ] || { echo "nothing to promote: ${snaps}/.in-progress" >&2; exit 5; }
if [ -e "${snaps}/${day}" ]; then
  rm -rf "${snaps:?}/.discard-${day:?}" 2>/dev/null || true
  mv "${snaps}/${day}" "${snaps}/.discard-${day}" || exit 6
fi
mv "${snaps}/.in-progress" "${snaps}/${day}" || exit 6
rm -rf "${snaps:?}/.discard-${day:?}" 2>/dev/null || true
ln -sfn "snapshots/${day}" "${root}/latest" || exit 7
date -Iseconds > "${root}/.rsched-backup-completed" || exit 8
exit 0
REMOTE
}

# offbox_remote_delete <root> <name…> — deletes nothing whose name is not a snapshot date.
offbox_remote_delete() {
  offbox_sh "$@" <<'REMOTE'
root="$1"; shift
snaps="${root}/snapshots"
for name in "$@"; do
  [ -n "${name}" ] || continue
  case "${name}" in
    [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) ;;
    *) echo "refusing to delete a name that is not a snapshot date: ${name}" >&2; continue ;;
  esac
  rm -rf "${snaps:?}/${name:?}"
done
exit 0
REMOTE
}

# mirror_offbox_ssh <root, as the far end spells it> <day>
mirror_offbox_ssh() {
  local root="$1" day="$2" rc=0 prepared mount held base sent
  begin_attempt offbox
  offbox_ssh_init
  if ! prepared="$(offbox_remote_prepare "${root}" 2>&1)"; then
    mount="$(awk '/^MOUNT/ {print $2; exit}' <<<"${prepared}")"
    echo "REFUSING (off-box tier over ssh): ${MIRROR_SSH}:${root} is not usable — its parent" >&2
    echo "          resolves to the mount '${mount:-unknown}' there (a share that is not" >&2
    echo "          mounted resolves to '/', and a snapshot may never land on a root disk)." >&2
    grep -v '^MOUNT ' <<<"${prepared}" | head -4 | sed 's/^/      /' >&2
    end_attempt refused "" "${MIRROR_SSH}:${root} refused (remote mount ${mount:-unknown})"
    return 1
  fi
  held="$(awk '/^SNAP/ {print $2}' <<<"${prepared}" | LC_ALL=C sort)"
  base="$(tail -1 <<<"${held}")"
  if [ "${base}" = "${day}" ]; then echo "  off-box already holds ${day} — refreshing it"; fi
  # The link base is a path at the far end: --link-dest is read by the receiver.
  offbox_transfer "${day}" "${base:+${root}/snapshots/${base}}" \
    "${MIRROR_SSH}:${root}/snapshots/.in-progress" \
    -e "ssh ${MIRROR_SSH_OPTS}${MIRROR_SSH_KEY:+ -i ${MIRROR_SSH_KEY}}" || rc=$?
  if [ "${rc}" -ne 0 ]; then
    echo "OFF-BOX MIRROR FAILED (rsync ${rc} over ssh) — the LOCAL snapshot ${day} is" >&2
    echo "                     complete and unaffected; only the off-box copy is behind." >&2
    keep_rsync_said offbox "${MIRROR_SSH}:${root}" "${rc}" "${OFFBOX_OUTPUT}"
    end_attempt failed "" "$(said_note "$(rsync_exit_words "${rc}") over ssh to ${MIRROR_SSH}")"
    return 1
  fi
  if ! offbox_remote_promote "${root}" "${day}"; then
    echo "OFF-BOX PROMOTION FAILED — the bytes are on ${MIRROR_SSH} under snapshots/.in-progress" >&2
    echo "                     and the next run resumes into it; no dated snapshot was moved." >&2
    end_attempt failed "" "remote promotion of ${day} failed"
    return 1
  fi
  sent="$(offbox_bytes_sent)"
  echo "  off-box ${MIRROR_SSH}:${root}: ${day} mirrored over ssh (${sent:-0})   elapsed: $(( $(date +%s) - ATTEMPT_STARTED ))s"
  end_attempt complete "${sent}"
  # The policy decides here, off the listing already paid for; one session deletes what it chose.
  choose_expired "${day}" < <(printf '%s\n%s\n' "${held}" "${day}" | sed '/^$/d' | LC_ALL=C sort -u)
  if [ "${#EXPIRED[@]}" -gt 0 ]; then
    offbox_remote_delete "${root}" "${EXPIRED[@]}" \
      || echo "  off-box retention: the delete session failed; the snapshots stay until the next run" >&2
  fi
}
