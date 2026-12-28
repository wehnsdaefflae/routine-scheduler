# Jobs — one routine, several standing pieces of work

Some routines look after a portfolio: several projects for one employer, each with its own partners, deadlines
and documents. As separate routines they would mean separate configurations drifting apart, and nothing that sees the
whole. With the **`jobs` setting** one routine keeps them as a list of **jobs**, and each run works through those that are
due.

## The setting

`capabilities.jobs: off | on` in `routine.yaml`, on the routine page under **Abilities → Run history, reminders, config &
jobs**. `off` is the default. It is a setting and not a permission: it changes how a routine organises its work, never what it may
reach. Where it is off, the `job` action does not exist and no gate below runs. A child run never holds it. YAML reads
a bare `on` as true, and the loader accepts that.

## A job

A job is a record in `.jobs/jobs.json`, a file the engine owns:

| Field | Meaning |
|---|---|
| `id`, `title`, `brief` | what it is; the brief stands alone, because a later run reads nothing else about it |
| `state` | `active`, `paused` (kept, never due) or `done` |
| `workspace` | a directory inside the routine, `jobs/<id>/` by default |
| `quiet_days` | due when it has not been processed for this long |
| `wake` | rests until this date, unless a check finds work |
| `carry` | what an earlier run left undone; the next run owes it |
| `last`, `history` | the last checkpoint, and the last twelve |
| `origin` | the routine this job used to be ([Merging routines](#merging-routines)) |

File actions cannot write the store, since a write that cleared a carry or faked a checkpoint would defeat the gate on the
finish. No script or shell command can either, in the jail or in the virtual machine ([sandboxing](sandboxing.md)). A run changes jobs with the
`job` action, whose verbs are `list`, `create`, `update`, `open`, `checkpoint` and `delete`. The operator uses the routine page. The
store is `rsched/fleet/jobs.py`, the action `engine/jobs/`.

## The workspace is the working directory

While a job is open, the run works in its workspace. Relative paths, `shell` and util calls, `script`, the `memory_*`
actions and the notes all resolve there, each with the workspace's own `scripts/`, `.memory/` and `state/`. The routine's own
scripts stay reachable, and its files by their absolute path.

So a whole routine can become a job unchanged, with its recipe, state, scripts and memory. A job's `main.md` and `stages/`
are part of the routine's recipe, which a run edits only with the recipe-authoring permission.

## One run

1. **Start.** A fresh run decides once which jobs are due. Its prompt lists them with the reason, then the ones resting. A
   resumed run keeps the same list.
2. **Open.** `job` with `verb: open` takes the next due job, or the one named by `id`, and answers with a briefing: why it is due, its
   brief, workspace, last checkpoint, recipe and state. Only one job is open at a time.
3. **Checkpoint.** This closes the job with an outcome (`advanced`, `no-work`, `blocked` or `deferred`) and a summary, which is the job's
   memory of the run. If the job's recipe has a `## Done when`, the checkpoint accounts for its lines. The next due job opens in the
   same observation.
4. **Finish.** A finish is set aside while a due job has no checkpoint. One action settles each job, so this cannot trap a run,
   and it does not apply to the last turn a run gets when its budget is spent.
5. **End.** Whatever was due and not checkpointed is carried to the next run, and the summary says so. A `deferred` job is carried
   too.

A run may open a job that is not due, and may create, change, pause or delete jobs. Deleting one keeps its workspace on disk.

## Which jobs are due

When in doubt a job is due: a wrong "due" costs a few turns, a wrong "not due" loses work.

- **The [run gate](run-gates.md) found work.** A check tagged `job: <id>` makes that job due. A check without a tag makes every job due. When
  the checks were not asked, as for a manual run or a trigger, every active job is due.
- **The job's own clock.** A carry, a wake date that has come or a quiet limit that has passed. A job with no
  check, no wake date and no quiet limit is due every time.

A job due by its own clock lets a scheduled fire through that the checks would have skipped. And when something else has already let
the fire through, the checks are still asked, so the run learns which jobs have work.

## In the console

The routine page's **Jobs** panel lists every job with its state, what the last run owed it, its workspace and its checks. The operator can pause,
resume and complete a job, between runs only, because a live run decided at its start what it owes. The run page's rail shows the jobs of
that run: the open one, those still due, and those checkpointed with their outcome.

| Route | Effect |
|---|---|
| `GET /api/routines/{slug}/jobs` | the list, and the current or last run's ledger |
| `PATCH /api/routines/{slug}/jobs/{id}` | changes `state`, `title`, `brief`, `wake`, `quiet_days` or `origin` |

## Merging routines

Several routines doing related work can become jobs of one. Each former routine's working tree becomes a workspace, unchanged, and the
old routine is switched off, not deleted, so its runs stay readable.

Other routines may still address the old one. A routine that is off reads nothing, so a report or a shared-store note to it is refused when it is
sent, with a suggestion of where to send it (`rsched/runs/recipients.py`). The job's `origin` makes that suggestion exact: it names the
routine that carries the work and the job inside it. Only the operator can set `origin`, with the `PATCH` route above.
