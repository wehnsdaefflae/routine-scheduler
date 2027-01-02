# shellcheck shell=bash
# What rsync printed on a copy that failed, kept WHOLE. The reason for a failure is in the lines
# before rsync's closing one, and they share no shape a filter could select them by.
# Sourced by deploy/backup.sh.

# Where the files go: under the local backup root, on a disk of its own, which still takes a write
# on a night the home disk is full. Set by backup.sh once the root is known.
SAID_DIR=""
# How many files are kept; the oldest beyond that leave.
SAID_KEEP="${SAID_KEEP:-30}"
# How many lines of it the log shows. The file holds every one.
SAID_LINES="${SAID_LINES:-12}"
# The file the last call wrote to; empty when it could not be written.
SAID_FILE=""

# keep_rsync_said <tier> <what was being copied> <rsync's exit> <everything it printed>
#
# Appends to the day's file for that tier, shows the first lines that are not rsync's statistics,
# and names the file. Printed by THIS shell: journald files a line under its unit by the writer's
# cgroup, and a pipeline's last process is gone by then. It never fails the night: a file that
# cannot be written costs the file, and the lines are shown all the same.
keep_rsync_said() {
  local tier="$1" what="$2" rc="$3" said="$4" file now line shown=0 more=0
  SAID_FILE=""
  file="${SAID_DIR}/${TODAY}-${tier}.log"
  printf -v now '%(%Y-%m-%dT%H:%M:%S%z)T' -1
  if [ -n "${SAID_DIR}" ] && mkdir -p "${SAID_DIR}" 2>/dev/null \
     && printf '== %s  %s  rsync exit %s\n%s\n\n' "${now}" "${what}" "${rc}" "${said}" \
          2>/dev/null >> "${file}"; then
    SAID_FILE="${file}"
  fi
  while IFS= read -r line; do
    case "${line}" in
      ''|'Number of '*|'Total '*|'Literal data: '*|'Matched data: '*|'File list '*) continue ;;
      'sent '*' bytes '*|'total size is '*) continue ;;
    esac
    if [ "${shown}" -lt "${SAID_LINES}" ]; then
      printf '      %s\n' "${line}" >&2
      shown=$(( shown + 1 ))
    else
      more=$(( more + 1 ))
    fi
  done < <(printf '%s\n' "${said}")
  if [ "${more}" -gt 0 ]; then printf '      … and %s more line(s)\n' "${more}" >&2; fi
  if [ -n "${SAID_FILE}" ]; then
    printf '      everything rsync printed: %s\n' "${SAID_FILE}" >&2
    drop_old_said
  else
    printf '      what rsync printed could not be kept under %s\n' "${SAID_DIR:-(no folder)}" >&2
  fi
}

# rsync's exit for its own --timeout: no data in either direction for STALL_S seconds.
RSYNC_STALLED=30

# What a stalled copy is called, in a note and in the log.
stalled_words() { printf 'moved nothing for %ss and was ended as stalled' "${STALL_S}"; }

# rsync_exit_words <exit> — the exit as a note names it, a stall said in words.
rsync_exit_words() {
  if [ "$1" -eq "${RSYNC_STALLED}" ]; then printf 'rsync exit %s: the copy %s' "$1" "$(stalled_words)"
  else printf 'rsync exit %s' "$1"; fi
}

# The note of a failed attempt, with where its reasons are when they were kept.
said_note() {
  if [ -n "${SAID_FILE}" ]; then printf '%s; what rsync printed: %s' "$1" "${SAID_FILE}"
  else printf '%s' "$1"; fi
}

# A file's name begins with its day, so the order of the names is the order of the nights.
drop_old_said() {
  local old
  while IFS= read -r old; do
    rm -f -- "${old}"
  done < <(find "${SAID_DIR}" -maxdepth 1 -type f -name '*.log' 2>/dev/null \
             | LC_ALL=C sort -r | tail -n "+$(( SAID_KEEP + 1 ))")
}
