#!/usr/bin/env bash
# Bundle the whole rsched STATE — everything that is NOT in the container image — into one archive,
# to migrate the system to another host. Home-relative paths, so it unpacks under any RSCHED_HOME.
#
#   deploy/bundle.sh [OUTFILE]
#
# A ONE-SHOT MIGRATION tool, not a backup: every run rewrites the homes, so the archive is stale at
# once, and that is harmless only because the migration ends by decommissioning the source host. For
# recurring protection use deploy/backup.sh, which reads the same inventory.
#
# WARNING: the archive carries SECRETS — config.yaml's bearer tokens and the Secrets store in
# ~/.config/routine-scheduler/, the linked messenger sessions, the `claude /login` token, and
# ~/.credentials where it is used. It is written readable by its owner alone; move it over scp/ssh
# only, and never commit it.
set -euo pipefail
umask 077

OUT="${1:-${HOME}/rsched-migration-$(date +%Y%m%d-%H%M%S).tgz}"

# shellcheck source=deploy/state-paths.sh
source "$(dirname "${BASH_SOURCE[0]}")/state-paths.sh"
rsched_collect_state_paths

TAR_EXCLUDES=()
for x in "${STATE_EXCLUDES[@]}"; do TAR_EXCLUDES+=("--exclude=${x}"); done

WARNFILE="$(mktemp)"
trap 'rm -f "${WARNFILE}"' EXIT

echo "bundling state → ${OUT}"
# The umask covers a new file; one being overwritten keeps the mode it has.
if [ -f "${OUT}" ]; then chmod 600 "${OUT}"; fi

# tar exits 1 for WARNINGS and >=2 for a real failure, and on a live instance a file that changes
# between tar's stat and its read is the norm. So only the second ends the script, and the first is
# reported below: a file that moved under tar is one whose copy may be torn.
set +e
tar czf "${OUT}" -C "${HOME}" "${TAR_EXCLUDES[@]}" "${STATE_PATHS[@]}" 2>"${WARNFILE}"
rc=$?
set -e

if [ "${rc}" -ge 2 ]; then
  echo "tar FAILED (exit ${rc}) — the archive at ${OUT} is NOT usable:" >&2
  sed 's/^/  /' "${WARNFILE}" >&2
  exit "${rc}"
fi

echo
echo "bundle ready: ${OUT}  ($(du -h "${OUT}" | cut -f1))"
echo "top-level entries:"; tar tzf "${OUT}" | awk -F/ '{print $1"/"$2}' | sort -u | sed 's/^/  /'

if [ -s "${WARNFILE}" ]; then
  echo
  echo "⚠  tar read these while they were being written — their copies may be TORN:"
  sed 's/^/     /' "${WARNFILE}"
  echo "   chrome-profile is the one that matters: it is a LevelDB store, and a torn copy"
  echo "   restores as a signed-out browser. For a clean capture, stop the sidecar first:"
  echo "     docker compose stop chrome && deploy/bundle.sh && docker compose start chrome"
fi

echo
echo "⚠  contains secrets (tokens, the Secrets store, linked sessions) — transfer over scp only, do NOT commit."
echo "   next:  scp \"${OUT}\" <user>@192.168.0.128:~/"
echo "          then follow deploy/DOCKER.md on the server."
