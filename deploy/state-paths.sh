#!/usr/bin/env bash
# The rsched STATE INVENTORY — the single list of what is not in the container image.
# Sourced, never executed: `deploy/bundle.sh` (one-shot migration tarball) and
# `deploy/backup.sh` (nightly dated snapshots) both read it, so the two cannot drift.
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
  git-repos/LLMSecTest_agentic         # a PROJECT WORKSPACE a routine works inside: carried for what
                                       # its remote does not hold — the gitignored `secrets/`, work
                                       # not pushed yet. Its regenerable bulk is excluded below
  git-repos/pytest-sarif-demo          # a reference repo that workspace's playbook names by path;
                                       # mounted read-only
)

# Deliberately NOT carried, listed so the invariant check can tell a decision from an oversight.
STATE_PATHS_NOT_CARRIED=(
  .cache/ms-playwright                 # a browser the `page-fetch` util downloads again on first use
  desktop-vm                           # the agent desktops' disk images (docs/desktop-sessions.md):
                                       # multi-GB files that change whenever a desktop is used, so
                                       # every snapshot would store them whole
)
# Two mounts have no HOME-relative path to list:
#   tor-data (volume)     — Tor's guard/consensus state: regenerable, meaningless elsewhere.
#   /srv/ObsidianVault    — a grant folder of the host's own document store, mounted read-only. It is
#                           not this instance's state; a migration mounts it on the new host.

# Build artefacts and per-boot runtime files: rebuilt on demand, and in the Singleton case harmful to
# restore. Chrome writes those as dangling symlinks naming the host and pid that hold the profile, so
# a restored one tells a fresh Chrome that another instance owns it.
#
# Both consumers match these against every file's HOME-RELATIVE name — tar's member names,
# rsync's `--relative` paths — so an entry that names a path is anchored to that home and a bare
# name matches at any depth. That shared reading is what lets ONE list serve both.
STATE_EXCLUDES=(
  # A project workspace's regenerable bulk, anchored so the names are excluded there and nowhere else.
  'git-repos/LLMSecTest_agentic/apps'
  'git-repos/LLMSecTest_agentic/venv'
  .venv
  __pycache__
  '*.pyc'
  node_modules
  SingletonLock
  SingletonSocket
  SingletonCookie
)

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
