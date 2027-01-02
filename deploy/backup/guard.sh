# shellcheck shell=bash
# The run's own guard, which stands where a time limit on the unit would. A run has no limit as a
# whole. A COPY is limited by whether it still moves (STALL_S, rsync's own --timeout). Every other
# step has no progress to measure and is short, so all of them TOGETHER get WEDGE_S seconds: a run
# past that is waiting on a target that stopped answering, and the guard ends it, or every later
# night would wait on the lock behind it.
#
# While the run lives the guard also stamps ALIVE_FILE, which is how readmodels/backup_state tells
# an attempt that is still running from one that died without leaving a row.
# Sourced by deploy/backup.sh.

# What the steps outside a copy may take in all, in seconds.
WEDGE_S="${WEDGE_S:-7200}"
# How often the guard looks, and stamps ALIVE_FILE.
GUARD_TICK_S="${GUARD_TICK_S:-20}"
# How long an ended run gets to record its attempt before it is killed.
GUARD_GRACE_S="${GUARD_GRACE_S:-30}"
# Beside the attempts file, on local disk every run may read. Stamped only where that folder exists.
ALIVE_FILE="${BACKUP_ALIVE_FILE:-${HOME}/routines/.control/backup-alive}"

COPYING=""       # exists while a copy is in flight: the guard does not count that time
WEDGED=""        # exists once the guard ended the run
GUARD_PID=""

copy_begins() { if [ -n "${COPYING}" ]; then : > "${COPYING}"; fi; }
copy_ends()   { if [ -n "${COPYING}" ]; then rm -f -- "${COPYING}"; fi; }

# Was this run ended by its guard?
wedged() { [ -n "${WEDGED}" ] && [ -e "${WEDGED}" ]; }

# What a run ended by the guard is called, in a note and in the log.
wedged_words() {
  printf 'the steps outside a copy took more than %ss in all: a target stopped answering' "${WEDGE_S}"
}

# below <pid> <not this one> — every process under <pid>, leaving out one subtree. Read from /proc,
# which every host has; a process tool is not installed everywhere this runs.
below() {
  local stat line pid parent found=" $1 " grew=1
  while [ "${grew}" -eq 1 ]; do
    grew=0
    for stat in /proc/[0-9]*/stat; do
      pid="${stat#/proc/}"
      pid="${pid%/stat}"
      if [ "${pid}" = "$2" ]; then continue; fi
      case "${found}" in *" ${pid} "*) continue ;; esac
      { IFS= read -r line < "${stat}"; } 2>/dev/null || continue
      line="${line##*) }"            # past the command's name, which may hold spaces
      parent="${line#* }"
      parent="${parent%% *}"
      case "${found}" in
        *" ${parent} "*) found+="${pid} "; grew=1; printf '%s\n' "${pid}" ;;
      esac
    done
  done
}

# end_run <signal> <the run> <the guard> — the run first, so its handler is pending when the step
# it waits on is ended; then that step, and everything else under the run but the guard. They are
# listed before the run is signalled: once it is dead, what was under it belongs to another parent.
end_run() {
  local victim under
  under="$(below "$2" "$3")"
  kill "-$1" "$2" 2>/dev/null
  for victim in ${under}; do kill "-$1" "${victim}" 2>/dev/null; done
}

# start_guard — call it once the lock is held: the two marks live beside the lock, which only one
# run holds at a time.
start_guard() {
  local night=$$
  COPYING="${LOCK}.copying"
  WEDGED="${LOCK}.wedged"
  rm -f -- "${COPYING}" "${WEDGED}"
  (
    set +e
    exec 9>&-          # never the lock: a guard that outlived its run would hold it
    spent=0
    while kill -0 "${night}" 2>/dev/null; do
      if [ -d "$(dirname "${ALIVE_FILE}")" ]; then
        printf '%(%Y-%m-%dT%H:%M:%S%z)T\n' -1 2>/dev/null > "${ALIVE_FILE}"
      fi
      # With no stream of the run's: a sleep that outlives the guard must hold none open.
      sleep "${GUARD_TICK_S}" < /dev/null > /dev/null 2>&1
      if [ -e "${COPYING}" ]; then continue; fi
      spent=$(( spent + GUARD_TICK_S ))
      if [ "${spent}" -ge "${WEDGE_S}" ]; then
        echo "WEDGED — $(wedged_words). Ending this run so the next one is not held up." >&2
        : > "${WEDGED}"
        end_run TERM "${night}" "${BASHPID}"
        sleep "${GUARD_GRACE_S}" < /dev/null > /dev/null 2>&1
        if kill -0 "${night}" 2>/dev/null; then end_run KILL "${night}" "${BASHPID}"; fi
        exit 0
      fi
    done
  ) &
  GUARD_PID=$!
}

# stop_guard — on every way out of the run. Never fails: it runs inside the EXIT handler.
stop_guard() {
  if [ -n "${GUARD_PID}" ]; then kill "${GUARD_PID}" 2>/dev/null || true; fi
  GUARD_PID=""
  copy_ends || true
}
