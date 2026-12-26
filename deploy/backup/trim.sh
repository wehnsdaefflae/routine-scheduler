# shellcheck shell=bash
# What is done before the copy so that it costs fewer files. On the off-box share every file is a
# network round trip, so the file count, not the byte count, is what a night takes.
# Sourced by deploy/backup.sh.

# How many days of run history the OFF-BOX tier carries; 0 carries all of it. The local tier keeps
# every run, and an aged-out one stays in each off-box snapshot taken while it was fresh.
# Not part of STATE_EXCLUDES in deploy/state-paths.sh: bundle.sh reads that list for a migration
# whose source host is then decommissioned, and that copy must be complete.
KEEP_RUNS_DAYS="${KEEP_RUNS_DAYS:-7}"

# Pack the state homes' git repositories before the copy (0 switches it off): a loose object is
# one file, a packfile holds thousands.
GC_REPOS="${GC_REPOS:-1}"

# A repository holding more loose objects than this is packed. The floor is ours because git's own
# threshold asks whether ONE repository is worth maintaining, while what costs a night is the sum
# over many small ones.
GC_LOOSE_FLOOR="${GC_LOOSE_FLOOR:-200}"

# How many; 0 for a directory that is no repository.
loose_objects() { find "$1/objects" -type f -path '*/??/*' 2>/dev/null | wc -l || true; }

# Pack one repository without reading its own config or hooks: a run can write both, and a gc
# executes what they name, here with the operator's rights. As in src/rsched/git/ownview.py, git
# gets a common dir of ours, linked to the repository's data; it stands in the config dir because
# a run can write every temp dir.
pack_repo() {
  local repo="$1" views="${HOME}/.config/routine-scheduler/git-views" view name rc=0
  # git would write through a link, onto a file the run itself cannot touch
  if [ -L "${repo}" ] || [ -n "$(find "${repo}" \( -path "${repo}/hooks" -o -path "${repo}/modules" \
       -o -path "${repo}/info" -o -path "${repo}/objects/??" \) -prune -o -type l -print -quit)" ]; then
    return 1
  fi
  mkdir -p "${views}" && view=$(mktemp -d "${views}/.pack-XXXXXX") || return 1
  printf '[core]\n\trepositoryformatversion = 0\n\tbare = false\n' > "${view}/config" || rc=1
  for name in HEAD index objects refs packed-refs logs worktrees shallow; do
    ln -s "${repo}/${name}" "${view}/${name}" || rc=1
  done
  # Never by git's own estimate (the automatic mode samples one object directory and packs
  # nothing here), never detached (git's default: it would rewrite objects while rsync walks
  # them), never pruning (a run may just have written an object nothing references yet).
  if [ "${rc}" -eq 0 ]; then
    GIT_COMMON_DIR="${view}" git -c core.hooksPath=/dev/null -c core.fsmonitor=false \
      -c gc.autoDetach=false --git-dir="${repo}" gc --no-prune --quiet 2>/dev/null || rc=1
  fi
  rm -rf "${view}"
  return "${rc}"
}

# Reports what it packed and NEVER fails the night: a repository that cannot be packed is copied
# as it is.
pack_loose_objects() {
  local before=0 after=0 packed=0 repo loose now
  if [ "${GC_REPOS}" -le 0 ]; then
    echo "  git objects: GC_REPOS=${GC_REPOS} — not packing"
    return 0
  fi
  if ! command -v git >/dev/null 2>&1; then
    echo "  git objects: no git on this host — not packing" >&2
    return 0
  fi
  # The homes' own repositories only, never a checkout a routine cloned for its work: that one may
  # be in the middle of a write.
  for repo in "${HOME}"/routines/.git "${HOME}"/routines/*/.git \
              "${HOME}"/conversations/.git "${HOME}"/conversations/*/.git \
              "${HOME}"/.local/share/routine-scheduler-libraries/.git; do
    [ -d "${repo}" ] || continue
    loose=$(loose_objects "${repo}")
    before=$(( before + loose ))
    if [ "${loose}" -le "${GC_LOOSE_FLOOR}" ]; then
      after=$(( after + loose ))
      continue
    fi
    if ! pack_repo "${repo}"; then
      echo "  git objects: ${repo#"${HOME}/"} could not be packed — snapshotting it as it is" >&2
      after=$(( after + loose ))
      continue
    fi
    now=$(loose_objects "${repo}")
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

# The aged run directories as rsync exclude patterns, one per line; empty when there are none.
RUNS_EXCLUDE_FILE=""

# Cannot fail: it runs in the EXIT trap, where a failure would become the script's status.
remove_aged_runs_list() {
  if [ -n "${RUNS_EXCLUDE_FILE}" ]; then rm -f "${RUNS_EXCLUDE_FILE}" || true; fi
}

# List every `routines/<routine>/runs/<run id>` older than KEEP_RUNS_DAYS, and nothing else:
# conversations keep their run folders at any age. The directory NAME gives the age (a run id is
# `<YYYYMMDD>-<HHMMSS>` UTC); an mtime moves whenever a run folder is touched. A name of any other
# shape is kept, since reading it as old is the direction that loses data.
collect_aged_runs() {
  local cutoff dir run_id aged=0
  if [ "${KEEP_RUNS_DAYS}" -le 0 ]; then
    echo "  run history: KEEP_RUNS_DAYS=${KEEP_RUNS_DAYS} — every run directory is carried"
    return 0
  fi
  if ! cutoff="$(date -u -d "${KEEP_RUNS_DAYS} days ago" +%Y%m%d 2>/dev/null)"; then
    echo "  run history: cannot compute the ${KEEP_RUNS_DAYS}-day cutoff — carrying every run" >&2
    return 0
  fi
  RUNS_EXCLUDE_FILE="$(mktemp "${TMPDIR:-/tmp}/rsched-backup-aged-runs.XXXXXX")"
  for dir in "${HOME}"/routines/*/runs/*; do
    [ -d "${dir}" ] || continue
    run_id="${dir##*/}"
    case "${run_id}" in [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-*) ;; *) continue ;; esac
    [ "${run_id:0:8}" -lt "${cutoff}" ] || continue
    # HOME-relative with a trailing slash: rsync matches it against the end of the path it sees,
    # and only a directory.
    printf '%s/\n' "${dir#"${HOME}/"}" >> "${RUNS_EXCLUDE_FILE}"
    aged=$(( aged + 1 ))
  done
  if [ "${aged}" -eq 0 ]; then
    remove_aged_runs_list
    RUNS_EXCLUDE_FILE=""
    echo "  run history: no run directory is older than ${KEEP_RUNS_DAYS} days — all carried"
  else
    echo "  run history: ${aged} run directories older than ${KEEP_RUNS_DAYS} days are not"
    echo "               carried tonight — each stays in the snapshots taken while it was fresh"
  fi
}
