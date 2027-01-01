#!/usr/bin/env bash
# The rsched STATE INVENTORY — the single list of what is not in the container image.
# `deploy/bundle.sh` (one-shot migration tarball) and `deploy/backup.sh` (nightly dated snapshots)
# both source it, so the two cannot drift. Executed, it prints the inventory, one sorted
# `<list><TAB><entry>` line each:  bash deploy/state-paths.sh
#
# The lists below are the PRODUCT's. One instance's own folders (a project workspace its
# docker-compose.override.yml mounts) come from the untracked file `state-paths.instance` beside this
# one, or from the file RSCHED_STATE_PATHS_FILE names; without one the inventory is the product's:
#   carry   git-repos/project-a          # HOME-relative; taken when present, like an optional home
#   exclude git-repos/project-a/venv     # regenerable bulk, anchored to the folder it lies in
#
# THE INVARIANT: every bind mount in docker-compose.yml that holds DATA appears in one of the first
# two lists below, or in the third, which declares it deliberately not carried. A mounted home that
# is not listed is lost by a migration or a disk failure; tests/deploy/test_deploy_state.py holds the
# compose file to these lists.
#
# Paths are HOME-relative, so `tar xzf … -C <RSCHED_HOME>` and an rsync into a snapshot folder
# both recreate the exact layout the compose file mounts.
#
# Both consumers read every file here as the HOST user, and one unreadable file fails its home — so
# every container that writes one of these homes writes as the same uid (RSCHED_UID).

# Core data. Absent = a broken install, so a consumer refuses rather than quietly skipping.
STATE_PATHS_REQUIRED=(
  git-repos/routine-scheduler          # the source tree self-audit edits + the daemon runs from
  .config/routine-scheduler            # SECRETS: config.yaml's tokens, the Secrets store
                                       # (secrets.env) — the gateway's keys among them;
                                       # endpoints, source_repo. The subscription LOGINS live
                                       # with the gateway's own stack (docs/model-gateway.md)
  routines                             # the routine repos, their runs, state, ledgers
  conversations                        # interactive sessions: routine-shaped, un-versioned, irreplaceable
  background                           # detached background runs a conversation launched, mid-flight
  .local/share/routine-scheduler-libraries   # the library repo: workflows/ + rules/ + utils/ (git)
)

# State that exists only once a FEATURE has been used. Real data, but its absence is a fresh install
# rather than a broken one.
STATE_PATHS_OPTIONAL=(
  .credentials                         # SECRETS: the key files an endpoint's `key_env_file` names;
                                       # nothing creates it, so many installs have none
  chrome-profile                       # the logged-in browser sessions (docs/browser-sessions.md)
  telegram-sessions                    # a LINKED SESSION is the credential — there is no API key to
  signal-sessions                      # re-enter, so losing one of these unlinks the account and
  whatsapp-sessions                    # the operator has to re-pair by phone
  .config/gh                           # `gh auth login`'s token, re-mintable only by a device flow
  .claude-daemon                       # the interactive `claude /login` token: the only credential
                                       # with the user:profile scope the quota read needs, and one
                                       # nothing can re-mint headlessly
)

# Deliberately NOT carried, listed so the invariant check can tell a decision from an oversight.
STATE_PATHS_NOT_CARRIED=(
  .cache/ms-playwright                 # a browser the `page-fetch` util downloads again on first use
  machine                              # the machine's disks (deploy/machine/PROTOCOL.md): multi-GB
                                       # files that change whenever it is used, so every snapshot
                                       # would store them whole. And its suspended memory, which may
                                       # hold the secrets of the commands that ran in it
  .local/share/rsched-vm/machine       # its broker's socket and key, made anew at a start, and its
                                       # settings, which the daemon writes from config.yaml
)
# One mount has no HOME-relative path to list: tor-data, a named volume of Tor's guard/consensus
# state, regenerable and meaningless elsewhere. The host's own disks (/mnt, /srv, /tmp) are not this
# instance's state either.

# Build artefacts and per-boot runtime files: rebuilt on demand, and in the Singleton case harmful to
# restore. Chrome writes those as dangling symlinks naming the host and pid that hold the profile, so
# a restored one tells a fresh Chrome that another instance owns it.
#
# Both consumers match these against every file's HOME-RELATIVE name — tar's member names,
# rsync's `--relative` paths — so an entry that names a path is anchored to that home and a bare
# name matches at any depth. That shared reading is what lets ONE list serve both.
STATE_EXCLUDES=(
  .venv
  __pycache__
  '*.pyc'
  node_modules
  SingletonLock
  SingletonSocket
  SingletonCookie
  routines/.scratch                    # runs' temporary files (docs/sandboxing.md): bulk that is
  conversations/.scratch               # removed with its run, and nothing a restored instance
  background/.scratch                  # would read
)

# Add the instance file's entries to the lists above. A file that is named but unreadable, or a line
# that is not one of the two forms, is refused: skipped, a home would go missing from every backup.
rsched_read_instance_paths() {
  local file kind value
  file="${RSCHED_STATE_PATHS_FILE:-}"
  if [ -z "${file}" ]; then
    file="$(dirname "${BASH_SOURCE[0]}")/state-paths.instance"
    [ -e "${file}" ] || return 0
  fi
  [ -r "${file}" ] || { echo "state inventory: cannot read ${file}" >&2; return 1; }
  while read -r kind value || [ -n "${kind}" ]; do
    value=" ${value}"                  # so that a comment in the path's place is one too
    value="${value%%[[:space:]]#*}"
    value="${value# }"
    value="${value%"${value##*[![:space:]]}"}"
    case "${kind}:${value}" in
      :* | \#*) ;;
      *:/* | *:*/ | *:*//* | *:. | *:./* | *:*/. | *:*/./* | *:.. | *:../* | *:*/.. | *:*/../*)
        echo "state inventory: ${file}: '${value}' is not a plain path under the home" >&2; return 1 ;;
      carry:?*) STATE_PATHS_OPTIONAL+=("${value}") ;;
      exclude:*?/?*) STATE_EXCLUDES+=("${value}") ;;
      *) echo "state inventory: ${file}: expected 'carry <path>' or 'exclude <folder>/<name>'," \
              "got '${kind} ${value}'" >&2; return 1 ;;
    esac
  done < "${file}"
}
# Sourced, a refusal ends the caller through its `set -e`; `return` is an error when executed.
rsched_read_instance_paths || return 1 2>/dev/null || exit 1

# Print the inventory, sorted, so that two of them compare with `diff`.
rsched_list_state_paths() {
  {
    printf 'required\t%s\n' "${STATE_PATHS_REQUIRED[@]}"
    printf 'optional\t%s\n' "${STATE_PATHS_OPTIONAL[@]}"
    printf 'not-carried\t%s\n' "${STATE_PATHS_NOT_CARRIED[@]}"
    printf 'exclude\t%s\n' "${STATE_EXCLUDES[@]}"
  } | LC_ALL=C sort
}

# Populate STATE_PATHS with every home that exists here: the required ones (refusing if one
# is missing) plus whichever optional ones this host has. Reports each skip on stderr so a
# thin copy is visible rather than silent.
rsched_collect_state_paths() {
  STATE_PATHS=()
  local p
  for p in "${STATE_PATHS_REQUIRED[@]}"; do
    [ -e "${HOME}/${p}" ] || {
      echo "MISSING: ${HOME}/${p} — has the daemon ever booted on this host?" >&2
      return 1
    }
    STATE_PATHS+=("${p}")
  done
  for p in "${STATE_PATHS_OPTIONAL[@]}"; do
    if [ -e "${HOME}/${p}" ]; then
      STATE_PATHS+=("${p}")
    else
      echo "skipping ${p} (feature never used on this host)" >&2
    fi
  done
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then rsched_list_state_paths; fi
