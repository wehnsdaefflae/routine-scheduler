# Child runs — decomposing a run's work

A **child run** is an isolated run with its own directory, its own budget, its own workflow and a declared
relationship to the run that started it. There is one concept. What differs is the **mode**, which says when the
child runs and who drives it:

| Mode | Started by | How it runs |
|---|---|---|
| `parallel` | the `child` action (the default mode) | alongside the parent, which keeps working |
| `sequential` | the `child` action with `mode: sequential` | as an ordered step; the parent waits for it before the next |
| `branch` | a person, forking a conversation at a message | alongside the original conversation; the person drives it |
| `oversight` | the engine's escalation ladder, or a person | at a turn boundary, while the supervised run waits |

`oversight` points the other way: every other child works for its parent, while an oversight run supervises the run
that started it, and its directive binds that run. A person can ask for one on a live run with the **supervise**
button (`POST /api/runs/{run_id}/supervise`), whether or not the routine's `ladder` is switched on. One ask starts one
oversight run.

A run's [phases](authoring.md) are something else: they say where a run is in its own work and start nothing.
Conversation branches are described in [conversations](conversations.md). The rest of this document is about the
modes that run inside the engine.

## The `child` action

```json
{"say": "Drafting the report from the gathered sources.",
 "kind": "child",
 "mode": "sequential",
 "prompt": "<a self-contained brief, including the previous step's result>",
 "workflow": "general-task",
 "label": "draft",
 "turns": 12}
```

| Field | Meaning |
|---|---|
| `prompt` | the brief; the child sees nothing else of the parent's conversation |
| `mode` | `parallel` (default) or `sequential` |
| `workflow` | a library workflow pattern; `general-task` by default |
| `label` | the child's name in the tree, and its address for messages |
| `turns` | the child's turn budget; `sequential` only |
| `model` | a role of the routine (`main`, `tool_call`, `supervisor`, `uncensored`) or a catalog model; `main` by default |

Both modes return at once and run the child in the background of the parent. The actions around it:

- **`wait`** blocks until the next child exits; `n` names one, `all` means every one. It also covers
  [background calls](background-tasks.md). It ends early when a message from the user arrives, so a conversation
  stays answerable, and after ten minutes unless `timeout_s` says otherwise.
- **`children`** lists every child with its state.
- **`kill`** with `n` stops one, including a command it is running. A child inside a model call cannot be
  interrupted and is reported as still stopping.

Order in the sequential mode is the parent's to keep: start one, `wait n=N`, and put its result into the next
brief. There is no pause for a child; stop it and start another with a better brief.

A pattern the library cannot provide is replaced by a built-in fallback, noted on the observation and
filed as a `child_recipe_unavailable` health event.

## When to use one

Which pieces a task splits into is only known at run time, so the workflow carries the decision and not the pieces.
`general-task` asks whether the work separates into chunks that would crowd out the rest of the run if done
inline:

- **Inline**, the common case: a few steps the run can verify itself.
- **Sequential children**: ordered steps, each needing the one before it.
- **Parallel children**: independent items with separate outputs.

## Limits and budgets

| Limit | Default | Scope |
|---|---|---|
| `max_child_runs` | 8 | the whole tree, counted afresh for each leg of a run |
| `max_child_depth` | 2 | how deep children may start children |
| running at once | 4 | the children of one parent |

A child's budget is **half of what its parent has left** when it starts, or what `turns` pins. Its usage is added
to the parent's when it exits. Parallel children are each sliced from the remainder they find and not netted
against each other, so together they can spend more than the parent had left; the run's own budget still ends
the tree once their usage has been counted. A child that reaches its own limit finishes `partial`, and
the parent reads the partial result and decides. Only the run's own budget stops the whole tree.

## What a child can reach

A child works in `runs/<ts>/sub/<n>/`. The number `n` is unique across every leg of the run, because it
names that directory.

- **Folders**: the parent's roots, plus the parent's own directory. A child briefed on the routine's
  `state/` files reads and writes them directly.
- **Resources**: secrets, connections, machines and folder grants, including those granted for this run. A grant for
  one action only is not passed on.
- **Capabilities**: none. A child holds no permission and no gated action, so no `shell`.
- **Scripts**: its own `scripts/` first, then the routine's.

The file actions keep every seal on every routine directory a child can reach: its workspace, each parent's
and the routine's. The recipe, `.memory/`, `LEDGER.md`, `routine.yaml` and `runs/` stay closed to it. The
jail keeps the routine's own closed for a child's utils and scripts too, and leaves the child's workspace
writable as a whole ([sandboxing](sandboxing.md) § `routine.yaml` is sealed at the action layer and in the jail).

Parallel children share the routine's tree, so give them separate outputs. A child never writes
`state/phase.json`, which belongs to the parent run.

## What a child hands back

When a child exits, the parent reads `CHILD RUN FINISHED (<mode>) — #n '<label>' …` with its status and
summary, at its next turn boundary or as the answer to a `wait`.

**Files are handed back by writing them to the child's own `artifacts/`.** On exit the engine copies them to the
parent's `artifacts/from-sub-<n>/` and names each path in the message. A child that writes nothing there
hands back its summary alone. Nothing writes into a shared directory, so parallel children cannot overwrite
each other. Branches (`from-branch-<slug>`) and [detached tasks](background-tasks.md) (`from-bg-<taskid>`) use the same
hand-back (`runs/handback.py`).

## Talking while it runs

Parent and child can write to each other with the ordinary `report` action:

- a child writes `target: "parent"`;
- a parent writes `target: "child:<label>"`.

The other side reads the message at its next turn boundary. Siblings cannot address each other: the parent holds
the labels, so it passes messages on. A message to a child that has already exited is refused. These messages
are no reports in the ledger and owe no answer, since both sides are gone when the run ends. The Messages page
lists them under hook activity, including one whose delivery failed.

**A child never waits for a person.** Its question becomes a deferred one, filed with the routine's own
questions and prefixed `[child run #n '<label>']`, and the child continues on its default. The answer reaches the
routine's next run.

## In the console

The rail of a run shows the tree of child runs: sequential (→), parallel (⇉) and oversight (↑), each with its
state, pattern and turn budget. A row links to the turn that started it. The transcript unfolds a child in place, and
the files card counts what children read and wrote, marked `↳`.

## When a run ends or resumes

**Children never outlive their parent.** A finishing parent stops every running child, and all of them share twelve
seconds to wind down.

A resumed run finds its unfinished children dead. Finished ones are already in the transcript. For each of the others
the engine says how far it got, where its directory is and whether its brief survived. `children` lists
it as `orphaned-by-resume`; `wait` and `kill` on it are refused with the same explanation. Read what it left, or
start a new child whose brief includes that work. Nothing is collected from it automatically.

Work that must outlive a reply or a restart is a [detached task](background-tasks.md).

## Process model

A child is a **thread** in its parent's process (`engine/children/`). A detached task is a process of its own. Each
is right for its purpose:

| | `child` | `detach` |
|---|---|---|
| Start | immediate | seconds: a request, a daemon tick, a new process |
| Budget | a slice of the parent's, added back at exit | its own |
| Lifetime | ends with the parent | outlives the reply |
| Answer | at a turn boundary, or to a `wait` | a message in the owner's inbox |

Separate processes for children would make the shared budget and the immediate wake into protocols over the disk, and
would need a reaper for children whose parent died. Threads give "a child never outlives its parent" for free.
Work that must survive belongs in `detach`, not in a different kind of child.

| Module | Owns |
|---|---|
| `engine/children/child.py` | the modes and their wording |
| `engine/children/build.py` | the directory, the context and what is inherited |
| `engine/children/manager.py` | admission, start, collection and kill |
| `engine/children/wait.py` | the `wait` action |
| `engine/children/orphans.py` | the children of an earlier leg |
| `engine/children/runtree.py` | messages between parent and child |
