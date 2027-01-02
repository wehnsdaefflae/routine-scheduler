# shellcheck shell=bash
# The attempt log: one JSON row per tier and attempt, in a directory every run may read, so a
# failed night can be diagnosed from inside a run's jail, where the unit's journal is unreachable.
# Sourced by deploy/backup.sh.
#
# The invariant: from `begin_attempt` to `end_attempt` an attempt is in flight, and however the
# script leaves in between — a signal, a failing command — it leaves exactly one row. Only SIGKILL
# leaves none; the started stamp with no completion after it, and a heartbeat that stopped
# (deploy/backup/guard.sh), are the evidence for that one.
# Bookkeeping never fails a backup: a row that cannot be written is dropped.

ATTEMPTS_FILE="${BACKUP_ATTEMPTS_FILE:-${HOME}/routines/.control/backup-attempts.jsonl}"

ATTEMPT_TIER=""        # the tier in flight, empty when none is
ATTEMPT_STARTED=0      # its start, in epoch seconds
RECORDING=""           # set while a row is being written
HELD_SIGNAL=""         # a signal that arrived meanwhile

# begin_attempt <local|offbox> — call it BEFORE the tier's first contact with its target.
begin_attempt() {
  printf -v ATTEMPT_STARTED '%(%s)T' -1
  ATTEMPT_TIER="$1"
}

# end_attempt <complete|failed|refused|killed> [transferred] [note]
#
# A signal arriving while the row is written is HELD until the attempt is closed: handled in
# between, it would record the same attempt a second time, as killed. When the writer died without
# a row, the attempt is still open for that signal to record.
end_attempt() {
  local now signal
  RECORDING=1
  printf -v now '%(%s)T' -1      # a builtin: a `date` process would die of the signal being held
  if write_attempt_row "${ATTEMPT_TIER}" "$1" "$(( now - ATTEMPT_STARTED ))" "${2:-}" "${3:-}"; then
    ATTEMPT_TIER=""
  fi
  RECORDING=""
  if [ -n "${HELD_SIGNAL}" ]; then
    signal="${HELD_SIGNAL}"
    HELD_SIGNAL=""
    on_terminated "${signal}"
  fi
  ATTEMPT_TIER=""
}

# A subshell, so that ignoring the signals ends with the row: the unit's stop signal reaches the
# whole process group, the writer included.
write_attempt_row() (
  trap '' TERM INT
  local dir
  dir="$(dirname "${ATTEMPTS_FILE}")"
  # Never with -p: that would create a MISSING routines home, which the next night would then find
  # and snapshot, empty, as a complete backup.
  [ -d "${dir}" ] || mkdir "${dir}" 2>/dev/null || return 0      # nowhere to write any row
  python3 -I - "$@" "${ATTEMPTS_FILE}" <<'PY' 2>/dev/null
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

# The TERM and INT handler. A stop of the unit signals the process group, and the run's own guard
# signals the run, so this is where a night cut short gets its row. The script then dies OF the
# signal: a handler that returned would let it exit 0, and systemd would read a killed night as a
# good one.
on_terminated() {
  local signal="$1" why="stopped from outside"
  if [ -n "${RECORDING}" ]; then
    HELD_SIGNAL="${signal}"
    return 0
  fi
  if wedged; then why="$(wedged_words)"; fi
  if [ -n "${ATTEMPT_TIER}" ]; then
    end_attempt killed "" "SIG${signal} — the attempt was cut short, not finished (${why})"
  fi
  stop_guard
  remove_aged_runs_list
  trap - "${signal}"
  kill -"${signal}" "$$"
}

# The EXIT handler. It must not change the exit status, and under `set -e` a failing command in an
# EXIT trap does exactly that — so nothing in here may fail.
on_exit() {
  local status=$? why="the script exited"
  if wedged; then why="$(wedged_words); the script exited"; fi
  if [ -n "${ATTEMPT_TIER}" ]; then
    end_attempt failed "" "${why} ${status} before the snapshot was complete" || true
  fi
  stop_guard
  remove_aged_runs_list
}
