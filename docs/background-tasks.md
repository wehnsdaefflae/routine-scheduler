# Background work — detached tasks and backgrounded actions

There are two ways to let something slow happen without sitting through it, at opposite ends of the scale:

| | What it is | Lives in | Survives the reply | Answers with |
|---|---|---|---|---|
| `detach` | a whole job for a conversation | its own process, started by the daemon | yes | a message in the conversation |
| `background: true` | one slow read or fetch | a thread of the same run | no | its observation, at a later turn |

A [child run](child-runs.md) sits between them: it decomposes a run's work and ends with it. Use `detach` only
for a job that is long and independent. Use `background: true` when the step belongs in this run and only the
waiting is the problem.

## Detached tasks: the `detach` action

A conversation's reply is one run, and everything inside it ends with it. A twenty-minute job that should run
while the conversation goes on needs a process of its own.

```json
{"say": "Kicking off the scrape in the background.",
 "kind": "detach",
 "prompt": "<a self-contained brief>",
 "workflow": "general-task",
 "label": "scrape"}
```

`workflow` and `label` are optional. The run then finishes its reply, the conversation continues, and the result
arrives as a message.

Only a **top-level conversation** can detach. A scheduled routine has nobody waiting for the result, and a child or a
detached task must not start more of them. No permission grants it; other runs never see the action.

A person starts one too: the composer's **⇥ background** control sends the message box as the task's
brief and starts no reply.

### The task's lifecycle

A detached task is a routine-shaped directory under `background_home`, and its `routine.yaml` names the conversation
that owns it. `DetachedManager` (`daemon/background/detached.py`) is the only writer there and runs every phase on the
scheduler's tick. All state is on disk, so a restart needs no recovery of its own.

1. **Intake.** The action left a request file in `background_home/.requests/`. The manager writes the task's directory and
   starts it; up to two tasks run at a time. The request is removed only once a run exists, so a crash in between is
   retried.
2. **Deliver.** When the task ends, its `artifacts/` are copied to the owner's `artifacts/from-bg-<taskid>/` and
   one message goes into the owner's inbox. The message has a fixed name, so a crash cannot deliver it twice.
3. **Wake.** An idle owner is resumed to relay the result. An owner in the middle of a reply reads the message at
   its next turn boundary.
4. **Digest.** The owner's `state/background.json` lists its tasks, and every reply sees them in its prompt.
5. **Clean up.** The task's directory is removed an hour after delivery, once the owner has read the message.

The task inherits the owner's models, isolation, permissions, capabilities and folders, including folders allowed for the
current run. It has its own budget: the default one with 60 minutes of wall clock. It cannot write or remove utils, use
memory, or detach. It cannot wait for a person, so its questions are filed as deferred ones.

A running task holds a pending restart like any other run, because the daemon's exit would kill it. Its wall-clock
budget bounds that wait. A task that ended just before a restart is delivered after it.

### Watching and cancelling

The conversation's rail has a **background** card with one row per task: its state, elapsed time, whether the result was
delivered, a link to its run page and the files it landed. The routes are in `web/conversations/background.py`:

| Route | Effect |
|---|---|
| `GET /api/conversations/{slug}/background` | the tasks, including requests not taken up yet (`queued`) |
| `POST /api/conversations/{slug}/background` | asks for one, as the composer does |
| `POST /api/conversations/{slug}/background/{taskid}/cancel` | stops one, or withdraws its request; 409 when nothing was running |

Deleting a conversation stops and removes its tasks.

## What the global pause holds

Under the global pause the scheduler starts nothing by itself (`scheduling/pause.py`). For detached tasks the check
sits in `DetachedManager.tick`, phase by phase, so the pass made at boot obeys it too:

| Phase | Under a pause | Why |
|---|---|---|
| intake | **held** | it starts a run; the request stays on disk and is taken up when the pause lifts |
| deliver | proceeds | it starts nothing, and the work is already paid for |
| wake | **held** | a resumed reply is a run; the message waits in the inbox and the first tick after the pause wakes the owner |
| digest, clean up | proceed | they only read or tidy what is on disk |

The wake must be held here because the engine's own pause check stops only runs that were active when the pause was
switched on; a freshly resumed one would run to its end. Held work is late, not lost, so it files no health event.

What the pause does to everything else that starts a run:

| Path | Under a pause |
|---|---|
| a routine's or a [lane](lanes-tags.md)'s scheduled fire | skipped and recorded |
| a [one-shot](schedule-once.md) that comes due | skipped and recorded |
| [trigger](triggers.md) events | held, and fired when the pause lifts |
| a lane's chain already under way | held |
| the wake for a message that arrived too late for a finished run | held |
| re-opening the runs a restart cut off | held |
| the single retry of a run the system killed | goes ahead |
| **run now** | goes ahead; it is the operator's own act |

## One action in the background: `background: true`

A read or a fetch marked `background: true` returns at once with a handle such as `bg1`. Its real observation is appended
at a later turn boundary, tagged with that handle. Every run can use it, scheduled ones included.

**Which actions.** `util`, `script`, `shell`, `websearch`, `code_search`, `read_file`, `view_image`, `memory_read` and
`read_rule` (`core/actionkinds.py`, `BACKGROUNDABLE_KINDS`). Every file, memory, util and rule write is refused, since a later action
could read state that has not been written yet, and so are the actions that steer the run. A backgrounded `shell`, `script` or `util`
can still write; ordering what it writes is up to the run.

**The gates run first.** Whatever has to be asked or refused is settled on the starting turn, because a thread has no turn
in which to wait for a person. Only the work is deferred, never the decision.

**There is no limit on how many may be in flight.** Each result needs a turn to be read, so the run's own turn budget
is the practical limit.

**Waiting.** `wait` returns on the next child exit or background landing, and `all` waits for both kinds. `children` lists
the calls in flight.

**Cancelling.** `kill` with `handle: "bg1"` drops the call at once, and its observation never arrives. Whether the work
stops depends on the action, and the observation says which happened (`stopped_work`):

- `util`, `script` and `shell` run as processes, so the whole process group is ended.
- The others run inside the engine and cannot be interrupted. They run to their end unread.

**What it costs is always counted.** Tokens spent by a backgrounded call are booked at a turn boundary, not in the middle of a
turn. That includes a cancelled call whose answer arrives later, and an abandoned one's as far as it is known when the run ends.

**Nothing disappears silently.** A run that ends with calls in flight gives them five seconds to land. Its summary then
names, in two different sentences, the results it never read:

| Recorded as | Meaning |
|---|---|
| `unread` | it landed after the last turn; the result is in the transcript |
| `abandoned` | it was still running; the result is lost |
| `cancelled` | the run dropped it |

These are fields of ordinary `observation` events, together with `background` and `handle`. The code is `engine/background/`:
`calls.py` for the threads, `booking.py` for the spend and `wording.py` for what the run reads.
