# Run gates — skipping a scheduled fire that has nothing to do

A run gate answers one question before a scheduled fire becomes a run: **is there work?** It is
the routine's own list of CHECKS — `run_gate: {enabled, timeout_s, checks: [...]}` in
`routine.yaml` — each a known question with parameters (`rsched/scheduling/gates/checks.py`), asked without a
model, before any engine process, endpoint or decomposition. A fire the gate skips costs
seconds instead of a run.

**The one rule every check obeys: it may answer "no work" only when it KNOWS there is none.**
Anything it cannot establish — a mailbox that refuses the login, a feed that times out, a state
file that does not parse, no earlier run to compare against — is WORK, with the reason naming
what could not be checked. A wrong "run" costs one ordinary fire; a wrong "skip" silently loses
work, which is the one failure a gate must not have. The fire is skipped only when EVERY check
answered "no work".

**A check may declare the opposite for itself: `on_unknown: skip`.** The default (`run`) is the
rule above and is right almost always. But a check that stays unreadable admits every fire for
as long as it stays that way and says so to nobody — one routine's GitHub query answered HTTP
422 for a month after a search-syntax change, and another's gate timed out on a slow volume.
Where a signal's unreadability is itself uninteresting, the routine says so on that one check;
the reason still names what could not be checked and the row still carries `unknown: true`, so
`gate.json` always distinguishes an admission by work from an admission by ignorance. It is
per check and never per instance: a routine opts one named check out, nothing opts the rule out.

## The checks

| kind | work when | key parameters |
|---|---|---|
| `mail` | mail waits in a mailbox — unread, or new since the last ok run | `host`, the login secrets (or `accounts_secret` + `account`), `folders` (a special-use flag such as `\All` names a folder whatever the server calls it), a WATCH LIST (`senders_file`, `from_any`, `subject_any` — a message counts when it meets any of them), `from_domains_not` |
| `url_changed` | a page, feed or API answers differently than at the last ok run | `url`, `select` (`body`, `feed`, `json:<dotted.path>`) |
| `files_changed` | a file under a folder is new or changed since the last ok run | `paths`, `glob`, `nonempty` (an intake folder the routine empties) |
| `unpaired_files` | a source file still has no output beside it | `path`, `match`, `output` (`{stem}`/`{suffix}`), `exclude` |
| `repo_changed` | a git repository has new commits since the last ok run | `path`, `ref` |
| `runs_since` | other routines have run since the last ok run (reviewers) | `min_runs`, `routines` |
| `state` | a file in the routine's own directory says work is waiting | `file`, `key`, `idle_values`, `missing_field` |
| `dates` | a dated duty is due | `from`/`until` (a window), or `file` + `key` (`*` maps over a list), `within_days`, `done_key`/`done_values` |
| `weekdays` | the first fire on one of these weekdays | `days` (0 = Monday) |
| `max_quiet` | the last ok run is older than this — a backstop every gate should carry | `days` |
| `script` | the routine's own predicate `scripts/admit.py` says so | — |

A check's own limits read the same way. `mail` reads the headers of a folder's newest 500
matching messages, as a mail reader shows them (folded lines unfolded, encoded words decoded),
over verified TLS; a folder with more, none of whose newest 500 counts, is work. `url_changed`
compares at most 8 MiB of an answer; a longer one is work. `files_changed` counts a file whose
inode changed since the last ok run — its mtime OR its ctime, since a file moved or synced in
keeps the mtime it had elsewhere. `dates` and `weekdays` read TODAY on the routine's own clock —
the zone its schedule is in — never the server's, which names a different day for hours around
midnight whenever the two differ.

`checks.KINDS` is the vocabulary: the console builds each check's form from it and
`checks.validate` checks a `routine.yaml` against it, so a kind cannot be half-added. An
enabled gate needs at least one check — with nothing to ask, either answer would be a lie.
Malformed gate settings reject loading, even when disabled.

## Checks a run writes for the next fire

A routine's own checks are written once, for every fire, by someone who cannot know what the
routine will be doing next week — and measured on 2026-11-08 they had skipped ONE of 118 gated
fires. The checks that were asked answered "work" on every fire because each watched a level no
run drained: a request queue waiting on air dates (14 of 14), models nobody could test (13 of
13), a phase value the idle list did not know (7 of 7), a state key that did not exist (4 of
5). The run that just did the work is the one party that knows what would make the NEXT fire
worth having, so it writes that down (`rsched/scheduling/gates/next_gate.py`):

```json
// state/next-gate.json
{"why": "the three queued shows air on the 14th; nothing else is pending",
 "checks": [{"kind": "dates", "from": "2026-11-14", "id": "air-date"},
            {"kind": "mail", "host": "…", "user_secret": "…", "password_secret": "…",
             "mode": "new", "from_any": ["seedbox"], "id": "seedbox-mail"}]}
```

An ordinary state file in the check vocabulary above. On by default for every gate; the operator
switches it off per routine with the Run gate section's *let each run write the checks for the
next fire* box (`run_gate.run_written: false`), after which the routine's own checks are asked on
every fire, the file is ignored, and no run is asked to write it. Every depth-0 routine run of a routine whose
gate is on and carries a `max_quiet` is asked for it at boot, in the digest's NEXT FIRE'S GATE
block (`engine/prompt/gate_digest.py`, docs/prompt-anatomy.md): what is in force for the next fire, how
the gate has been doing, the routine's own checks to copy secret and path names from, and the
check kinds. The run writes the file, leaves it when it is still right, or deletes it.

**Its checks REPLACE the routine's for the next scheduled fire** — `scripts/admit.py` included.
A fire is skipped only when every check answers "no work", so specific checks added BESIDE
general ones could only make skips rarer. Deleting the file, or an empty `checks` list, hands
the next fire back to the routine's own gate.

**What a run cannot change.** A written check is a model's guess about where its next work will
come from, and a guess that forgets one source loses that work silently — the one failure a gate
must not have. So:

- every built-in reason below is asked first, whoever wrote the checks;
- the routine's own `max_quiet` is the FLOOR: always asked (as the check `backstop`), a run may
  shorten it and never lengthen it, and a routine whose gate carries none takes no written gate
  at all — the floor is what bounds the cost of that one mistake;
- `script` is not a run's to name, and a written gate holds at most 12 checks.

**A written gate that cannot be used is set aside, never fatal.** It does not parse, a check
fails validation, it would lengthen the floor, or — judged at preparation, which alone holds the
grants — it reads a path outside the routine's roots or names a secret the routine is not
granted: the fire asks the routine's own checks instead and records why in `gate.json`'s
`source.rejected`, which the next run's digest shows it. The *Test the gate now* button never
reads the file: it asks the checks the operator is looking at.

**The baseline.** "Since the last ok run" means the newest ADMITTED run that finished ok (a
skipped fire processed nothing and is passed over); the checks that compare contents keep a
FINGERPRINT per check in that run's `gate.json`. No such run is itself work.

## Keys every check may carry

Beside its kind's own parameters: `id` (names it in `gate.json`), `job` (below), and
`on_unknown` — `run` (the default, the rule above) or `skip`, what this check answers when it
cannot be READ. A value that is neither is refused when the config is saved, because a check
silently believed to fail closed while it admits every fire is worse than no policy at all.

## Checks that watch a job

A routine that keeps JOBS (docs/jobs.md) tags a check with the job it watches: `job: <id>`
beside `kind` and `id`, on any kind but the routine's own `max_quiet` backstop (a job's rest is
its `quiet_days`). The kit never reads the tag; the engine does, from the run's `gate.json`: a
tagged check that found work makes its job due this run, an untagged one that found work makes
every job due. Such a routine's checks are asked even when a built-in reason below has already
admitted the fire — the reason travels to the kit as `admit_reason`, the decision is "run", and
every check still answers — because WHICH jobs have work is what the run needs from them.

## Reasons that run before any check is asked

Built in, never configured, because each one is work by construction:

- freight waits in the inbox (a message, a report addressed to the routine) — the ONE inbox
  predicate (`engine/inbox.has_pending_messages`, read by `scheduling/gates/builtin.pending_inbox`),
  fail-open like every gate read: a `msg-*` file it cannot parse counts as work. A CLOSURE is
  not freight — a `closes: true` reply ends a thread and asks nothing, so it waits unconsumed
  for the next admitted run. Counted, closures had
  been the gate's biggest single leak: 10 of the 43 fires the inbox admitted up to 2026-11-08
  held nothing else, nine of them rules-review's;
- an answer to one of its questions waits to be read (an answer never STARTS a run, but a fired
  one must not be skipped past it);
- a note from a routine sharing one of its stores waits (`rsched/fleet/sharedstores.py`);
- for a routine that keeps jobs, a job is due by its OWN clock — work an earlier run left
  (`carry`), a wake date that has come, a quiet limit passed, or no check watching it
  (`rsched/jobs.clock_due`): nothing else would ever bring the routine back for it;
- the last admitted run did not finish ok — it may have left work behind;
- its recipe changed since the last ok run (`tuning.yaml`, `main.md`, `stages/`,
  `state/finish-line.json`): a revised recipe can add work. **Not `routine.yaml`**: a settings
  edit leaves the gate applying as configured (the operator's ruling, R2813 — one routine's gate
  had been bypassed on five of its six admitted fires, every one by his own settings edits, three
  of them to the gate itself). To fire once after a settings change, use *Run now*, which skips
  admission by design (below). A run reads its recipe at boot, so
  those count from when the last ok run STARTED; it reads the finish line again at its finish
  and stamps it there (a distance per open outcome), so the finish line counts from when that
  run ENDED — measured from the start, the run's own stamp read as a change and no routine
  whose runs keep an accounting could ever be skipped.

## Which fires are gated

Only fresh `schedule` and `lane` attempts. Run now, CLI run-once, triggers,
one-shots, conversations, background jobs and resume bypass it; "run lane now" still gates its
members. Inbox arrival during a gate evaluation that decided "skip" overrides the skip without
consuming anything.

## Where it is set

On the routine page, in the **Run gate** section of the *Schedule & gate* group: the gate's
on/off switch, its timeout, and the list of checks — add one from the menu of kinds, fill its
form, remove it again. The `script` kind opens `scripts/admit.py` beside the list, starting from
a template when the file does not exist yet; the script saves with its own button. Every other
change lands with the page's one accept like any other setting. *Test the gate now* asks the
checks as shown — saved or not — through the real admission path and starts no run
(`POST /api/routines/{slug}/gate/test`). A settings pattern can carry a gate for its kind
of work (`docs/patterns.md`). `GET /api/routines/{slug}` returns `run_gate` whole; `PATCH`
accepts a partial one, validated whole after the merge.

## The custom predicate

`scripts/admit.py` — not `gate.py`: three routines already run a `scripts/gate.py` as an IN-RUN
check runner; ticking the gate over those would have failed every fire. It receives one
JSON argv argument with `version: 1`, `routine`, `run_id` and the fire `reason`, exits zero and
prints exactly one UTF-8 JSON object:

```json
{"version":1,"decision":"skip","reason":"No new source records"}
```

Use `decision: "run"` to admit. The reason must be non-empty and at most 1000 characters. Each
output stream is limited to 16 KiB. Malformed output, a non-zero exit, a missing script,
authorization failure, sandbox refusal, overflow or timeout is a **gate that could not answer**:
never an implicit skip, and — since 0.772.0 — the fire is ADMITTED rather than killed (below).
Gate code is operator-trusted, not proven pure: it must not consume inbox entries, advance
cursors or perform the routine's work.

Five things about that object cost real fires before they were written down here. Each passed
the previous stage cleanly, so none was visible until a fire died:

- **The context is a POSITIONAL argument**, not a flag: `python3 scripts/admit.py
  '{"version":1,"routine":"<slug>","run_id":"…","reason":"schedule"}'`. A predicate whose
  argument parser accepts only flags exits 2 on every fire.
- **`decision` is the string `"run"` or `"skip"`** — not a boolean, and not the work / no-work
  vocabulary the gate's own surfaces use everywhere else. `version` is the integer `1`.
- **Extra keys are refused exactly as hard as missing ones.** The object carries those three
  keys *and nothing else*, so a predicate that prints its own diagnostics beside them — a count,
  a verdict word, its own findings — is rejected, which is a natural thing for an author to
  write. Put diagnostics on **stderr**, which is kept in `gate-stderr.txt` and shown by the Test
  button.
- **The exit code is not the channel.** A non-zero exit is rejected before stdout is read at
  all, so a predicate that exits `0`/`10` to mean run/skip and prints nothing has never been
  asked anything. Print the object; exit zero.
- **A gate a RUN wrote replaces the routine's checks**, `scripts/admit.py` among them (above),
  so a fire asking a written gate does not ask the script at all. A predicate that looks
  un-asked usually is.

**Check it before a fire does**: *Test the gate now* on the routine's page — `POST
/api/routines/{slug}/gate/test` — runs the real admission path (`admission.decide`: the same
jails, the same preparation, the same argv and the same stdout parse) against a throwaway run
directory, and answers with the decision, each check's answer and the predicate's stderr.
Nothing is recorded as a run and no baseline is written, so it is safe to call as often as
editing needs. It is the only way to exercise the header, the invocation and the output protocol
without spending a scheduled fire on them.

Its docstring header reuses `net:`, `secrets:` and validated `fs:` declarations; `calls:` is
rejected. Required central secrets need persistent grants; scoped secrets belong to their
routine; ungranted optional secrets are withheld. A gate declaring no dependencies runs on the
engine's own interpreter; a dependency-bearing one requires a preprovisioned
`scripts/.venv/bin/python` (`rsched/execution/scriptenv.py`, F764 — admission never installs), and missing
packages fail normally.

## Execution and isolation

The accepted run id is reserved first. Gate execution holds the normal concurrency slot, before
any engine process. The declarative checks run as `scheduling/gates/kit/run.py` — standard library only —
inside a Landlock jail built from what the listed kinds need and nothing else (network only for
`mail` and `url_changed`; only the secrets their parameters name; the paths they
read). The custom predicate gets its own jail, built from its header. Admission requires the
strict shared sandbox even if the server permits degradation for ordinary utilities: `fs: roots`
includes configured roots and the shared stores among them; `fs: none` or an absent header
includes only the shared sandbox base (own directory, temporary space, toolchain, library);
`fs: ro /path` and `fs: rw /path` mount only paths already covered by persistent grants with
the requested access; RO never upgrades to RW. Malformed, empty or duplicate declarations
fail closed; no one-run grants are inherited.

The timeout (an integer 1–300 s) covers interpreter startup, filesystem, secret and sandbox
preparation and the checks themselves. Preparation runs in a dedicated same-source interpreter
with private stdin configuration and a tracked process group, never in an uncancellable
event-loop thread; timeout and abort kill that group, and the gate ends when its process does —
a descendant that left the group (`setsid`) holding the inherited stdout/stderr no longer keeps
the gate and its slot past the deadline: its pipes are closed on it. Diagnostic stderr is kept in
`gate-stderr.txt`, bounded to 16 KiB, apart from protocol stdout.

Engine launch retains its process handle through cancellation. An abort during the launch
handshake kills and reaps the acquired process group before publishing `run_started`, keeps the
aborted status and releases ownership once.

## What a decision leaves behind

A skip writes `state: finished`, `outcome: skipped`, zero usage and turns, `result.md` and
`gate.json` (the decision, its reason, each check's answer, and — when checks were asked —
`source`: `{"kind": "run", "why", "written", "checks"}` for a written gate, `{"kind": "routine"}`
otherwise, plus `rejected` when a written one was set aside). The routine page's run history
shows both in each verdict's hover, and the job ledger maps a written check's `job:` tag from
`source.checks` (`next_gate.checks_in_force`). It advances a lane even under
stop-on-failure. An admitted run's `gate.json` carries the fingerprints the next fire compares
against. Errors write failed status and gate metadata; bypasses record their reason. There is
no second agent loop and no gate retry.

## What the gate has done

A check that has answered "work" on every ask has never let a fire skip: while it stands, the
gate costs its seconds and saves nothing. `measures/gate_yield.py` reads the last 20 judged
fires' `gate.json` and counts, per ROUTINE check, how often it was asked and how often it found
work (a written check's ids are that run's own, so written gates get a skip count instead). A
routine check asked at least 5 times that answered work every time is a NOTE on the setup surface
(`gate:<id>`, `setup/surface_gate.py`, remedy `edit_gate`: narrow or drop it, landing on its
row in the Run gate section) with its newest reason, which is usually the diagnosis — and the
same reading heads the run's NEXT FIRE'S GATE block, so the run writing the next gate sees which
of the routine's checks it should not copy. The `max_quiet` backstop is never named: "no work" is
its normal answer.

A check that could not be READ answers work by default (`on_unknown`, above), so it looks exactly
like a busy one — and wants the opposite remedy. A routine check asked at least 3 times whose
EVERY ask was `unknown` is therefore its own finding, `always_unknown`, surfaced as
`gate-unknown:<id>` and named in the digest block; `never_idle` leaves it alone rather than
telling the operator to narrow a check that never answered anything. The case this exists for
ran unreadable ("could not check — HTTP 422") on six of six asks for a month, admitting every
fire by ignorance, with nothing saying so.

A fire whose gate ERRORED — a deadline or a cancellation — asked no check at all, so it is
neither judged nor an admission: the reading counts it in its own `errored` column and the digest
block names it. Counting it as an ordinary admitted fire is what made two of one routine's
timeouts, a month apart, read as gates that asked and found work.

**A gate that could not answer ADMITS the fire** (0.772.0). A check which cannot establish its
answer counts as WORK — that is the gate's own doctrine, and the error case inverted it: until
then an exception in preparation or in the predicate called the fire FAILED and it was gone. A
withdrawn gate secret, a kernel that dropped Landlock, or a predicate whose argv, header or
output protocol the author had got wrong therefore took out every scheduled fire of that routine
before turn 0, each loss visible only to someone who opened the dead run — and for a monitoring
routine, whose whole purpose is to look, "do not run" is the worse of the two defaults. So the
fire runs and the failure is recorded instead: `decision: error` in `gate.json` (neither judged
nor an admission — the `errored` column above) plus a **`fire_gate_failed`** health event naming
the exception, whose detail says the fire ran and that nothing judged it. It is the counterpart
of `finish_gate_failed` at the other end of a run, and the event a health sweep reads first.

A CANCELLED fire is different and still ends the run: `run_canceled`, because somebody asked for
exactly that. It has to be written here rather than by the engine — no engine ever started, so
the engine's own event cannot fire and the reap finds a run that is already terminal.
