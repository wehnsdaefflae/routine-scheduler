# Admin conversations

An **admin conversation** is an ordinary conversation in which one reply runs with capability gating
lifted: every gated action kind, every reserved util and the previous runs, whatever the
conversation's own capabilities say. It is for the moments when you drive a conversation by hand and
want the full toolset without editing its permissions first.

Admin lifts **capability** gating only. The structural and ownership gates hold as they do for any
run ([What admin does not lift](#what-admin-does-not-lift)).

## Enabling admin for the instance

Admin is off for the whole instance until the daemon's process environment carries
`RSCHED_ADMIN_TOKEN`. With the variable unset or empty no request can obtain admin, and the toggle
has no effect.

1. Choose a long random value, for example
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Treat it like the API token.
2. Put it in the environment the daemon starts with. For the Docker service that is the `rsched`
   service's `environment:`, in the host's own `docker-compose.override.yml`
   (see `deploy/DOCKER.md`).
3. Run `docker compose up -d`. The configuration changed, so it recreates the container, which ends every
   running run: run `rsched drain` first and `rsched drain --resume` afterwards. The restart sentinel does
   not do it, because the container it relaunches keeps its old environment.

**The Secrets store does not feed the daemon's environment.** A token saved only under Settings →
Secrets enables nothing.

**Save the same name in the Secrets store as well.** The commands a run starts inherit the daemon's
environment, minus every name the store holds and the call does not declare
(`rsched/execution/childenv.py`). While the store does not hold `RSCHED_ADMIN_TOKEN`, every util,
script and `shell` command can read the token.

## Using it — the Admin toggle

The composer of a new conversation and the composer of an existing one each have an **admin** button.

1. Click **admin** and paste the token. The browser keeps it in session storage, which both composers
   share. The server never stores it.
2. The button reads **admin: on** and turns red.
3. Each message you send carries the token. The server compares it on every request and, on a match,
   unlocks the leg that message starts.
4. Click **admin: on** to turn it off. The browser forgets the token.

A wrong token is not reported: the message is sent and the leg runs without admin.

The unlock covers one leg:

- It applies to the leg the message **starts**. A message sent while a reply is still running joins
  that reply and changes nothing about it.
- A later message without the token starts an ordinary leg.
- A child run never inherits it. It builds its own policy, with capabilities off.

### From a script

Send `x-admin-token: <token>` beside the usual `Authorization: Bearer <api-token>` on one of these:

| Route | What becomes an admin leg |
|---|---|
| `POST /api/conversations` | the new conversation's first reply |
| `POST /api/conversations/{slug}/message` | the reply the message resumes |
| `POST /api/runs/{run_id}/converse` | the reply it resumes, when the run is a conversation's |

The header is an additional factor and never replaces the bearer. The bearer must be the operator's
token: the `routine_token` reaches no route that changes anything. On a routine's run the header lifts
nothing, because only a root conversation can hold an admin leg.

## What admin lifts

| Gate | Under admin |
|---|---|
| gated action kinds: `write_util`, `revise_util`, `remove_util`, `write_rule`, `write_recipe`, `detach`, `schedule_run`, `shell` | open |
| reserved utils, those a util calls included | callable |
| previous runs under `runs/` | readable |
| `remind` at any scope | open |

## What admin does not lift

- **`runs/`** stays read-only and engine-owned.
- **`routine.yaml`** stays the user's. No run writes it.
- **A recipe** stays sealed unless the run holds the `write_recipe` capability through the
  `recipe-authoring` permission, or the operator resumed a finished run with recipe editing on.
- **The confirmation dials** still decide which writes to the util, rule and reminder libraries ask
  you first.
- **Secrets, folders and machines** still need their own grants.
- **The `job` action** follows the jobs setting.
- **`create_routine` and `manage_lane`** make their change directly only in a conversation; elsewhere
  they file a proposal.
- **The workflow's `tools:` allowlist** still decides which kinds a run is offered.

## The audit trail

Every action taken under admin appends one line to `<routines_home>/.control/admin-audit.jsonl`: the
time, the run id, the action kind and a brief of at most 200 characters with secrets screened out. The
line is written after the action. Writing it is best-effort, so a disk error does not stop the run.

The token itself is never logged and is never handed to the engine as an unlock. The web layer
compares it and leaves a one-time marker in the run directory, which the engine reads and deletes when
the leg starts.

## Rotating the admin token

1. Generate a new value. Put it in the daemon's environment, and in the Secrets store under the same
   name.
2. Recreate the container as in [Enabling admin](#enabling-admin-for-the-instance).
3. In a browser that had admin on, turn it off and on again with the new token. Messages sent with the
   old one run without admin.

To revoke admin entirely, remove the variable from the daemon's environment and recreate the
container.
