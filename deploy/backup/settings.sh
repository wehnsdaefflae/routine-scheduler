# shellcheck shell=bash
# Where this instance's two tiers go: the file naming its disk, share, host and key, which no tracked
# file does. Sourced by deploy/backup.sh before the parts that use the values.
#
# The file is the untracked `backup.instance` beside backup.sh, or the one RSCHED_BACKUP_SETTINGS_FILE
# names; deploy/backup.instance.example documents it. It has three readers: this one,
# rsched-backup.service (EnvironmentFile=) and readmodels/backup_state, which looks for the stamps
# there. They quote and expand differently, so a value that would need either is refused here.

BACKUP_SETTINGS=" RSCHED_BACKUP_LOCAL RSCHED_MIRROR RSCHED_MIRROR_SSH RSCHED_MIRROR_SSH_ROOT RSCHED_MIRROR_SSH_KEY "
BACKUP_SETTINGS_FILE="${RSCHED_BACKUP_SETTINGS_FILE:-${DEPLOY_DIR}/backup.instance}"

# Set each variable the file gives a value, unless the environment decides it. Fails on a line
# it cannot read: skipped, a misspelt name would leave a tier without its target.
read_backup_settings() {
  local line name value preset=" "
  if [ ! -e "${BACKUP_SETTINGS_FILE}" ] && [ -z "${RSCHED_BACKUP_SETTINGS_FILE:-}" ]; then return 0; fi
  if [ ! -r "${BACKUP_SETTINGS_FILE}" ]; then
    echo "backup settings: cannot read ${BACKUP_SETTINGS_FILE}" >&2
    return 1
  fi
  for name in ${BACKUP_SETTINGS}; do
    if [ -n "${!name+set}" ]; then preset+="${name} "; fi
  done
  # The file's login leads to the file's own folder: a run told of another one must not land there.
  if [ -n "${MIRROR_ROOT:-${RSCHED_MIRROR:-}}" ]; then
    preset+="RSCHED_MIRROR_SSH RSCHED_MIRROR_SSH_ROOT RSCHED_MIRROR_SSH_KEY "
  fi
  while read -r line || [ -n "${line}" ]; do
    case "${line}" in '' | '#'*) continue ;; esac
    name="${line%%=*}"
    value="${line#*=}"
    if [[ "${line}" != *=* || "${BACKUP_SETTINGS}" != *" ${name} "* ]]; then
      echo "backup settings: ${BACKUP_SETTINGS_FILE}: expected one of${BACKUP_SETTINGS}as NAME=value," \
           "got '${line}'" >&2
      return 1
    fi
    if [[ ! "${value}" =~ ^[A-Za-z0-9@%+:,./_-]*$ ]]; then
      echo "backup settings: ${BACKUP_SETTINGS_FILE}: the value of ${name} must be plain: no quotes," \
           "spaces, comment, '~' or '\$'" >&2
      return 1
    fi
    if [[ "${preset}" != *" ${name} "* ]]; then printf -v "${name}" '%s' "${value}"; fi
  done < "${BACKUP_SETTINGS_FILE}"
}
