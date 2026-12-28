# Run gates: skipping a scheduled fire that has nothing to do

A run gate answers one question before a scheduled fire becomes a run: is there work? It is the
routine's own list of checks in `routine.yaml`, each a known question with parameters, asked without
a model and before any engine process starts. A fire the gate skips costs seconds instead of a run.

```yaml
run_gate:
  enabled: true
  timeout_s: 30          # 1 to 300, for the whole evaluation
  run_written: true      # a run may write the next fire's checks
  checks:
    - {kind: files_changed, id: intake, paths: [~/intake], nonempty: true}
    - {kind: max_quiet, days: 7}
```

**A gate answers "no work" only when it knows there is none.** Whatever it cannot establish is work,
with a reason naming what could not be checked: a mailbox that refuses the login, a feed that times
out, a state file that does not parse, no earlier run to compare against. A wrong "run" costs one
ordinary fire. A wrong "skip" silently loses work. The fire is skipped only when every check answered
"no work".

The code is `scheduling/gates/`: `admission.py` decides and records, `prepare.py` builds the jail,
`checks.py` is the vocabulary, `kit/` answers the checks inside the jail.

## The checks

| kind | work when | key parameters |
|---|---|---|
| `mail` | mail waits in a mailbox: unread, or (`mode: new`) arrived since the last ok run | `host`, `user_secret` and `password_secret` (or `accounts_secret` and `account`), `folders`, a watch list (`senders_file`, `from_any`, `subject_any`), `from_domains_not` |
| `url_changed` | a page, feed or API answers differently than at the last ok run | `url`, `select` (`body`, `feed`, `json:<dotted.path>`), `token_secret` or `auth_source` |
| `files_changed` | a file under a folder is new or changed since the last ok run | `paths`, `glob`, `nonempty` (any file is work: an intake folder the routine empties) |
| `unpaired_files` | a source file has no output beside it | `path`, `match`, `output` (`{stem}`, `{suffix}`), `exclude` |
| `repo_changed` | a git repository has new commits since the last ok run | `path`, `ref` |
| `runs_since` | other routines have run since the last ok run | `min_runs`, `routines` |
| `state` | a file in the routine's own directory says work is waiting | `file`, `key`, `idle_values`, `missing_field` |
| `dates` | a dated duty is due | `from` and `until` (a window), or `file` and `key` (`*` maps over a list), `within_days`, `done_key` and `done_values` |
| `weekdays` | no ok run yet on one of these weekdays | `days` (0 = Monday) |
| `max_quiet` | the last ok run is older than this; the backstop every gate should carry | `days` |
| `script` | the routine's own predicate `scripts/admit.py` says so | none |

`KINDS` in `scheduling/gates/checks.py` is the vocabulary. The console builds each check's form from
it, and `routine.yaml` is validated against it. An enabled gate needs at least one check, because with
nothing to ask either answer would be invented. Malformed gate settings are refused when the config
loads, even when the gate is off.

Every check may also carry:

| key | meaning |
|---|---|
| `id` | its name in `gate.json`; `c1`, `c2`, … when omitted |
| `job` | the job it watches (below) |
| `on_unknown` | `run` (default) or `skip`: what this one check answers when it cannot be read |

`on_unknown: skip` is for a signal whose unreadability is itself uninteresting. A check that stays
unreadable otherwise admits every fire for as long as it stays that way. It is set per check and there
is no setting for the whole instance. The row still carries `unknown: true`, so `gate.json` tells an
admission by ignorance from an admission by work.

What some checks read:

- **`mail`** opens folders read-only over verified TLS and moves no flag. A special-use flag such as
  `\All` names a folder whatever the server calls it. A message counts when it meets any part of the
  watch list; with no watch list every message counts. It reads the headers of a folder's newest 500
  matching messages; when there are more and none of those counts, that is work.
- **`url_changed`** compares at most 8 MiB. A longer answer is work.
- **`files_changed`** goes by a file's modification time or its inode change time, whichever is
  newer, because a file moved or synced in keeps the modification time it had elsewhere. It
  watches the whole tree under each path. **`nonempty` asks the other question** — "does this
  folder still hold work?" — and looks at the folder's OWN level only, because an intake folder
  is usually emptied by moving its files into an archive beside them (`events/done/`), and a
  file filed away there is not waiting any more. A folder whose work really does arrive in
  subfolders asks for them back with a `**` glob.
- **`dates` and `weekdays`** compare against today's date in the routine's own `schedule.tz`, the zone
  its schedule fires in. A job's wake date is judged by the same clock.

"Since the last ok run" means the newest admitted run, which must have finished `ok`. A skipped fire
processed nothing and is passed over. `url_changed` and `repo_changed` compare a fingerprint that run
left in its `gate.json`; without one the check is work.

A check reaches only what its kind needs: the network for `mail` and `url_changed`, the secrets it
names (owned by the routine or granted to it), and folders inside the routine's own filesystem roots.

The three kinds that walk a folder — `files_changed`, `repo_changed`, `unpaired_files` — are given a
FOLDER, and a path naming a regular file is refused: `rsched validate` fails the command, and a gate a
run writes is set aside for the routine's own with that reason in the fire's `gate.json`. Such a check
could never be answered, and an unanswerable check counts as work, so it would admit every fire of
that routine for as long as the file stood — invisibly, on any day the gate's other reasons would have
admitted the fire anyway. To watch ONE file, name the folder holding it and narrow with a `glob`. A
path that does not exist YET is not refused: a folder a run creates on its first fire is a legitimate
thing to watch.

## Checks a run writes for the next fire

A routine's own checks are written once for every fire. The run that just did the work knows what
would make the next one worth having, so it can write that down in `state/next-gate.json`:

```json
{"why": "the three queued shows air on the 14th; nothing else is pending",
 "checks": [{"kind": "dates", "from": "2030-11-14", "id": "air-date"},
            {"kind": "mail", "host": "…", "user_secret": "…", "password_secret": "…",
             "mode": "new", "from_any": ["seedbox"], "id": "seedbox-mail"}]}
```

These checks replace the routine's for the next scheduled fire, `scripts/admit.py` included. Added
beside the general ones they could only make skips rarer. The file stays in force until a run changes
it. Deleting it, or an empty `checks` list, hands the next fire back to the routine's own gate.

Every top-level run of a routine whose gate is on and carries a `max_quiet` is asked for it in its
state digest (`engine/prompt/gate_digest.py`). `run_written: false`, a box in the Run gate section,
switches the mechanism off: the file is ignored and no run is asked to write it.

A written check is a model's guess about where its next work will come from, and a guess that forgets
one source loses that work silently. So a run cannot change these:

- **The built-in reasons** below are asked first, whoever wrote the checks.
- **The routine's own `max_quiet` is the floor.** It is always asked, as the check `backstop`. A run
  may shorten it and never lengthen it. A routine whose gate has none takes no written gate, because
  the floor is what bounds the cost of a wrong guess.
- **`script` is not a run's to name**, and a written gate holds at most 12 checks.

A written gate that cannot be used is set aside. When it does not parse, fails validation, would
lengthen the floor, reads outside the routine's roots or names a secret it was not granted, the fire
asks the routine's own checks and records why in `source.rejected` of `gate.json`. The next run's
digest shows it.

## Checks that watch a job

A routine that keeps [jobs](jobs.md) may tag a check with the job it watches: `job: <id>`, on any
kind but `max_quiet` and `script`. A tagged check that found work makes its job due this run; an
untagged one makes every job due.

Such a routine's checks are asked even when a built-in reason has already admitted the fire, because
which jobs have work is what the run needs from them. The decision stays "run".

## Reasons that run before any check is asked

These are built in and never configured, because each is work by construction
(`scheduling/gates/builtin.py`, `scheduling/gates/baseline.py`):

- **Freight waits in the inbox**, a message or a report addressed to the routine. A file that cannot
  be parsed counts. A reply that closes a thread (`closes: true`) does not: it asks nothing and waits
  for the next admitted run.
- **An answer to one of its open questions waits.** An answer never starts a run, but a fire must not
  be skipped past it.
- **A note from a routine sharing one of its stores waits.**
- **A job is due by its own clock**, for a routine that keeps jobs: work an earlier run left, a wake
  date that came, a quiet limit that passed, or no check watching it.
- **The last admitted run did not finish ok**, so it may have left work behind.
- **The recipe changed since the last ok run started**: `main.md`, `stages/` or `tuning.yaml`.
- **The finish line changed since that run ended** (`state/finish-line.json`). It counts from the end
  because a finish stamps the file itself.

`routine.yaml` is not on that list: after a settings edit the gate applies as configured. *Run now*
skips admission and is the way to fire once after such an edit.

## Which fires are gated

Only fresh fires with the reason `schedule` or `lane`. *Run now*, `rsched run-once`, triggers,
one-shots, conversations, background tasks and a resume bypass the gate. *Run lane now* still gates
its members. Freight that arrives while the gate is deciding to skip overrides the skip and stays in
the inbox.

## Where it is set

On the routine page, in the **Run gate** section: the switch, the timeout, the list of checks and the
box that lets runs write the next fire's checks. The `script` kind opens `scripts/admit.py` beside the
list, and that file saves with its own button. Everything else lands with the page's one accept.

*Test the gate now* asks the checks as shown, saved or not, through the path a fire takes
(`POST /api/routines/{slug}/gate/test`). It starts no run, records nothing, and leaves no baseline, so
it is safe to repeat. It never reads `state/next-gate.json`. It answers with the decision, each
check's answer and the predicate's stderr.

`GET /api/gate/kinds` lists the check kinds and their parameters. `GET /api/routines/{slug}` returns
`run_gate` whole; a `PATCH` may send part of it, and the result is validated whole. A
[settings pattern](patterns.md) can carry a gate for its kind of work.

## The custom predicate

`scripts/admit.py` receives one positional JSON argument and prints one JSON object:

```sh
python3 scripts/admit.py '{"version":1,"routine":"<slug>","run_id":"…","reason":"schedule"}'
```

```json
{"version":1,"decision":"skip","reason":"No new source records"}
```

- **The argument is positional.** A parser that accepts only flags exits 2 on every fire.
- **`decision` is the string `run` or `skip`**, and `version` is the integer `1`. The reason is 1 to
  1000 characters.
- **The object carries those three keys and nothing else.** Diagnostics go to stderr, which is kept in
  the run's `gate-stderr.txt` and shown by the Test button.
- **Exit zero.** A non-zero exit is refused before stdout is read, so an exit code cannot carry the
  answer.
- **It is not asked when a declarative check already found work, or when a run-written gate stands.**

It is not named `gate.py`, because a routine may keep a script of that name as a check runner of its
own.

The predicate is trusted code of the operator's and is not proven pure: it must not consume inbox
entries, advance cursors or do the routine's work. Its docstring header declares what it needs, like
any script's (`scheduling/gates/admit_script.py`): `secrets:`, `net: outbound`, `fs:`. `calls:` is
refused, the source is at most 256 KiB, and declared dependencies must already be installed. `rsched
validate` prints every header defect ahead of a fire.

## Isolation and time

The checks and the predicate each run in a strict Landlock jail, whatever the server's sandbox mode
says; a kernel that cannot provide it makes the gate fail to answer, it is never relaxed. The
environment is scrubbed to the secrets the gate names. The checks' jail is read-only: none of the
routine's write roots, and the routine's own directory to read only. The predicate's jail carries the
routine's write roots, and leaves the unsealed part of its own directory writable. For a routine whose
commands run in [the machine](machine.md), the predicate runs there too, and waking the machine counts against
the deadline; the checks stay on the host.

The whole evaluation runs in killable child processes under one deadline, `timeout_s`, preparation
included. When it ends, the child's process group is killed. Each output stream is limited to 16 KiB.

## When the gate cannot answer

Malformed output, a non-zero exit, a missing script, a missing secret, a sandbox refusal or the
deadline is a gate that could not answer. The fire is **admitted**, for the reason every unreadable
check is work. `gate.json` records `decision: error`, and a `fire_gate_failed` health event names the
cause and says that nothing judged the fire.

A fire somebody cancels during the gate is different: the run ends `aborted`, with a `run_canceled`
event.

There is no gate retry and no model anywhere in the path.

## What a decision leaves behind

| file | content |
|---|---|
| `gate.json` | `decision` (`run`, `skip`, `bypass`, `error`), its reason, each check's answer, the `fingerprints` the next fire compares against, and `source`: whose checks were asked |

A check's answer is `{id, kind, work, reason, elapsed_s}`, with `fingerprint` where the kind leaves one
and `unknown: true` where it could not be read. `elapsed_s` is what that one check cost of the deadline,
measured around the check itself. Nothing else times a gate: without it a check taking 44 s of a 45 s
deadline and one taking 0.3 s read alike in every record, right up to the fire that is lost. A fire
recorded before the kit timed its checks carries no figure, and reads as untimed rather than as instant.
| `gate-stderr.txt` | what the checks or the predicate wrote to stderr |
| `status.json`, `result.md` | for a skip: `state: finished`, `outcome: skipped`, and the reason |

`source` is `{"kind": "run", "why", "written", "checks"}` for a written gate and
`{"kind": "routine"}` otherwise, with `rejected` when a written one was set aside. A skip is not a
failure, so a lane goes on to its next member. The routine page's run history shows each verdict.

## What the gate has done

`measures/gate_yield.py` reads the last 20 judged fires and counts, per routine check, how often it
was asked and how often it found work. The findings are notes on the
[setup surface](rules-permissions.md) and also head the run's NEXT FIRE'S GATE block:

| finding | when | what it means |
|---|---|---|
| `gate:<id>` | asked at least 5 times, work every time | while this check stands no fire is ever skipped: narrow or drop it |
| `gate-unknown:<id>` | asked at least 3 times, unreadable every time | the check is broken, which looks exactly like a busy one: fix or drop it |
| `gate-slow:<id>` | its slowest ask spent half the gate's `timeout_s` or more | one doubling of its own cost and the gate misses the deadline, so the fire is admitted unjudged and costs a whole run |

`near_deadline` in `measures/gate_yield.py` is the one definition of the last, shared by the setup
surface and the digest. The margin is a FRACTION of the gate's own `timeout_s` (`NEAR_DEADLINE`, half),
not a count of seconds, because deadlines here run from 1 s to 300 s. It judges each check's SLOWEST ask
in the window, since the gate is lost by its worst one; a check no record of which was timed is not
named at all.

`max_quiet` is never named by the first, since "no work" is its normal answer. A written gate's checks
have ids of that run's own, so they are counted APART, under `run_written`, and never pooled with the
routine's: a rate across the window would be read against fires the check never saw. They are not
left unread, though — a written check costs the fire just as much, and the digest is where every run
is asked to write one — so they get the same never-idle and always-unknown readings, against the
fires each check was written into, and the digest names them as `A WRITTEN check …`. The setup
surface shows the routine's own only: a written check is the run's to fix, not a config row for the
operator.

A fire whose gate gave no answer is neither judged nor an ordinary admission. It is counted as
`errored`, apart from both.
