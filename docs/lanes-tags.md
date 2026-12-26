# Lanes, shared stores and tags — how routines relate to each other

Routines relate to each other in three independent ways, each answering its own question:

| | What it decides | How many per routine | Where it is recorded |
|---|---|---|---|
| **lane** | when a set of routines fires, and in what order | at most one, enforced | `.control/lanes.json` |
| **shared store** | which files a set of routines reads and writes together | any number | each routine's own `fs_write_roots` |
| **tags** | what a routine is about | any number | `tags:` in its `routine.yaml` |

They are kept apart so that one decision never silently makes another. What a routine may do (permissions, rules, budgets, models) is none of
the three and stays in its own `routine.yaml`; [patterns](patterns.md) are how such settings are compared.

## Lanes

A lane is an ordered list of routines. Firing it starts a **chain**: each member runs once, the next one starting when the one before has
ended.

**Schedule.** A lane may have a cron of its own. While it does, its members' own crons are suppressed, so each routine has one way to
fire. A lane without a cron fires only when somebody runs it. Pausing a lane stops its cron and nothing else.

**Failure.** `on_failure` is `stop` (end the chain) or `continue`. A lane may leave it to the instance's default, which is `stop` unless changed. Any
outcome but `ok` counts as a failure, as does a member that no longer exists. A member that is switched off or retired is passed over without
failing the chain.

**A chain keeps the members it started with.** Editing the lane changes the next chain. A lane has at most one chain in flight, and a chain
continues after a restart. When a restart is pending, the daemon takes it between two members, provided nothing else is running.

**A missed fire is skipped, not made up.** That holds whether the daemon was down or scheduling was paused. The lane next runs on its own
clock.

**At most one lane per routine**, because a routine in two scheduled lanes would fire twice. A flow that needs a step at both ends uses two
routines, one placed first and one last.

### When a lane does not fire

A lane that is failing to fire looks like one with nothing to do, so every such case files a health event, listed at `GET /api/health/blocked`
([run analytics](run-analytics.md)):

| Event | What happened |
|---|---|
| `lane_fire_refused` | the previous chain is still in flight |
| `lane_fire_paused` | scheduling was paused at the fire time |
| `lane_fire_missed` | the daemon was down at the fire time |
| `lane_chain_stopped` | a member failed and the remaining ones did not run |
| `lane_chain_member_skipped` | a member is not a routine any more |

Their subject is the lane's id, an opaque handle, except in the last, where it is the member.

## Shared stores

A shared store is a directory directly under `<routines_home>/.control/group-stores/`. A routine shares it by naming that directory among its own
`fs_write_roots`. Nothing else records the sharing, so it cannot disagree with itself (`rsched/fleet/sharedstores.py`). To the run it is an
ordinary write root. A root above the stores covers all of them and shares none.

The directory's name is fixed, because routines refer to these paths in memory they wrote themselves.

Every run of a sharing routine reads in its prompt which stores it shares and with whom, and how to avoid collisions: writes replace
whole files and the last one wins, so each routine writes files named after itself (`<slug>-<topic>.md`) and treats common files as mostly
read-only.

### Notes between routines that share a store

A **note** is for coordination, such as "the file you need is ready". Work that somebody must act on is a `report`, which is tracked until it is
answered. A note is a file the sender writes with an ordinary `write_file`:

    <store>/notes/<to-slug>/note-<anything>.json     {"from": "<slug>", "ts": "<time>", "text": "…"}

The addressee's next run reads its notes at the start and deletes them. A note starts no run and owes no answer. One start shows at most the
twenty newest and says how many older ones were dropped. Notes do not appear on the Messages page.

**A note that nobody would read is refused when it is written**, if the addressee does not share the store or starts no runs. The refusal names
the routines that would read it, or suggests a `report`. Removing a stranded note is always allowed. The check covers the file actions only; a
script or shell command can write past it.

## Tags

`tags:` says what a routine is about. The dashboard's search matches them, and they change no behaviour.

## Where each is edited

- **Lanes** are edited on the Routines page: a lane's row has run now, pause and edit, and the page's menu creates lanes and sets the failure default. In a
  conversation, the `manage_lane` action does the same. In a scheduled run that action can list lanes, and any change becomes a proposal for the operator.
  A child run may not use it.
- **Shared stores** are edited on each routine's page, in its folder settings. A run may propose the change (`ask_user` with a `config_patch` on
  `fs_write_roots`). Removing a store from every routine leaves its files on disk.
- **Tags** are edited on the routine's page.

## Why a lane owns nothing but timing

Timing must be exclusive and sharing need not be. A lane that also carried files or settings would mean that routines sharing a store must fire
together, and that moving a routine to another lane changes what it may reach. A timing decision must never be a permissions decision. Deleting a lane
returns its members to their own crons and changes nothing else.
