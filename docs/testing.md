# The test suites and the gates

Where a test lives, how the suites run, how a test is proven, the floors the suite holds, and the
release gate and merge that rest on them. The Commands section of `CLAUDE.md` is the short form.

## Where a test lives

`tests/` itself holds only the root conftest. A test file sits in the folder of what its assertions
read:

| folder | holds |
|---|---|
| `tests/<package>/` | the tests of one `src/rsched/<package>`. A sub-folder exists only where the source has a sub-package of that name (`tests/policy/test_test_placement.py`) |
| `tests/ui/<page>/` | browser tests of one console page; `shell`, `transcript`, `files`, `a2ui` and `components` under `tests/ui/` hold what every page shares |
| `tests/console/` | tests that read `static/` and `vendor/` as files, without a browser |
| `tests/policy/` | scans of the tree for a convention, text that is itself the contract, and closed vocabularies; a ratchet file lies beside the test that enforces it |
| `tests/docs/`, `tests/deploy/`, `tests/seeds/` | tests of those trees, `tests/seeds/` for `library-seed/` and `util-seed/` |
| `tests/harness/` | tests of the suite's own machinery |
| `tests/live/` | tests against real endpoints, skipped without `RSCHED_LIVE_TESTS=1` |
| `tests/support/` | every shared builder, imported by its bare name (`from helpers import …`) |

A test that drives a route, a command or a scripted run belongs to the area that serves it.

No folder under `tests/` is a package. Pytest runs with `--import-mode=importlib`, so two folders may
hold the same file name; `tests/support/` may not hold one twice, and is the only folder on the import
path.

**A builder two files need lives in `tests/support/`**, never in a test module or a conftest
(`tests/policy/test_shared_builders.py`): the merge reads a change to `test_*.py` as reaching that file
alone. With one caller it stays local. `scripted_endpoint.py` replays canned model replies and is the
main engine harness; `scripted_run.py` drives a whole run through it.

## How a test is written and proven

- **It goes red when the code breaks the behaviour it names.** Before trusting a new or merged test,
  break that behaviour in the source, in a scratch copy: invert the condition, return early, drop the
  guard. Watch the test fail, then restore. A test that stays green holds nothing. When a second guard
  still refuses, remove both.
- **Prove a rerun-shielded test without its shield.** A failing test is retried twice, a browser test
  four times. `--reruns 0` lifts the first; a browser test carries its own marker, which only
  `--force-reruns 0` overrides.
- **Never lose protection in a merge.** When tests are merged or deleted, each old case keeps a named
  survivor that has been seen red for it. Two different assertions are two cases. An input taken from a
  real failure stays as a parametrized case.
- **Assert the behaviour, not the source text.** A pin on wording belongs in `tests/policy/`, and only
  where the text is the contract.
- **An absence asserted before anything is present proves nothing.** `to_have_count(0)` right after
  `page.goto` passes against a page that has not rendered. Assert something that must be there first,
  then the absence; `tests/policy/test_test_modules.py` checks the order.
- **A docstring is one paragraph**: what is held, and the one-line why. The file is named
  `test_<behaviour>.py`, without an id and without repeating its folder.
- **A test is hermetic**: no network, no real `~/routines`, no real config. It waits for a condition,
  never for a fixed time.
- **A test that takes over a second by design** (a real process, signal or deadline) carries `slow`.
  `-m "not ui and not slow"` leaves those out of an inner loop.

## Running the fast suite

`uv sync` installs the venv on Python 3.12. `.python-version` pins the interpreter the engine image runs
(`tests/policy/test_python_pin.py`). A session refuses to start on another minor version, and when
`rsched` is imported from another checkout: in a worktree that borrows a venv, set
`PYTHONPATH=<tree>/src`.

```
uv run pytest -q                                              # the fast suite: parallel, no network
uv run pytest tests/engine/loop/test_finish_turn.py -q        # one file; -k <name> for one test
uv run pytest -q -n0 -s <path>                                # serial, for debugging
```

- **Policy first.** `tests/policy/` runs before everything else, and a policy test that fails for good
  ends the session with exit 2 (`tests/support/policy_first.py`). A selection of policy tests alone runs
  to its end, and so does one that names tests by node id. The scanners share one read of the tree
  (`tests/support/tree_index.py`).
- **Workers.** `-n auto` means one fewer than the cores, at most `FAST_WORKERS`, and fewer when memory is
  short (`tests/support/browsersource.py`).
- **Memory admission** (`tests/support/memgate.py`). A session waits until its charge fits: the host's
  available memory and this container's cgroup for a fast or serial selection, the `uitest` cgroup
  alone for a browser selection. A watchdog then ends the session with SIGINT when the cgroup's hold
  passes the charge by `SLACK_MB` — but only once that hold is the session's own process tree, or
  the cgroup has come within `RESERVE_MB` of its enforced `memory.max`. The charge is the session's
  measured hold and the reading is the whole cgroup's, so a resident co-tenant otherwise ends a
  suite that never approached its own charge, with gigabytes free. After
  `RSCHED_TEST_MEM_WAIT_S` (1200) it starts anyway, under that watchdog. `RSCHED_TEST_MEM_WAIT=0` switches
  off the wait and the watchdog. The charges are measured; the module says how to measure them again.
- **Slow items are named.** Every run lists its slowest tests (`--durations`, pinned by
  `tests/harness/test_suite_durations.py`). The slowest legitimate test takes well under a minute, and
  `timeout = 300` catches only one that never ends.
- **Reruns are named too** (`-rR`), so a flake that was absorbed can be found and fixed at its cause.
- **Any warning is a failure.** A waiver in `pyproject.toml` names the message it forgives.
- **Shortcuts the suite takes** are set in the root conftest: `RSCHED_SKIP_DOCS_BUILD`,
  `RSCHED_RETRY_BASE_DELAY` and `RSCHED_SKIP_REVIEW_LEG`. The tests of those paths clear them.

Live tests run with `RSCHED_LIVE_TESTS=1`. `tests/live/test_live_judge.py` scores every judge model in use,
and a candidate named by `RSCHED_JUDGE_MODEL`, against a person's labels.

## The browser suite

`tests/ui/` drives the real console with Playwright over a stub runner: no scheduler, no engine, no
model. Its conftest marks the whole folder `ui`, and the default selection is `-m "not ui"`, because an
inner loop of many minutes would not be used. Any selection can be named: `-m ui` is the browser suite,
`-m ""` is everything. A release needs both suites green.

A fast run ends by saying that the browser suite did not run, and says so louder while `static/` has
uncommitted changes. Exercise every UI change in it.

**It runs in the `uitest` container, never beside the daemon.** It launches a Chromium per worker, and in
the engine container those would share the daemon's memory cgroup, where the kernel can take the daemon
and every live run with it:

```
flock /tmp/rsched-gates.lock docker compose exec uitest \
  /opt/rsched-venv/bin/python -m pytest -q -m ui
```

- `uitest` is the engine image in a cgroup of its own. It mounts the checkout and a read-only browser
  cache, and nothing live.
- The release gate reaches it from the engine container through a spool: `deploy/uitest/submit.py` hands
  over the job and streams it back, `deploy/uitest/runner.py` runs it.
- A finished job carries the peak of that container's memory (`deploy/uitest/cgroupmem.py`). It never
  says that no OOM happened, because a restart starts a fresh cgroup: read the host's `journalctl -k`.
- To watch a test, attach to the `chrome` sidecar from the engine container: set `RSCHED_TEST_CDP`,
  `RSCHED_TEST_BIND` and `BROWSER_CDP_TOKEN` as `tests/ui/conftest.py` says. All browser tests then share
  that one browser, so they run on one worker.
- A page that shows a renderer error box fails its test, unless the test carries `renders_errors`.
- **A screenshot answers layout, never whether glyphs painted**: in the container, labels in a sans-serif
  font can come out blank. Measure the label's own text node instead (`Range.selectNodeContents`, then the
  width of its client rect).

## The floors

A floor is a check that holds for every test or every module, whoever wrote it. Never weaken one to make
a test pass.

| floor | what it refuses |
|---|---|
| sandbox (`tests/support/production_guard.py`) | a write inside the live instance's homes, starting this package's CLI (that child would load the production config), and moving a branch of a repository outside the temp folders. The session's OWN temp tree is the exception, wherever it lies: a run's commands have no `/tmp`, so `TMPDIR` is the run's scratch folder under the routines home, and a suite run from inside a run would otherwise be refused its basetemp. Of two roots containing a path the deeper one decides, so a protected home inside the temp tree is still protected |
| render (`tests/support/render_guard.py`) | an observation whose renderer raises. Everything `executor.dispatch` and `route.dispatch_action` return is rendered, because a test of the result dict says nothing about the words a run reads |
| double conformance (`tests/policy/test_double_conformance.py`) | a test double that has what the real class has not, or lacks what it has (below) |
| one process (`_one_test_process` in `tests/conftest.py`) | the split `engine-run` makes to put a guard above itself (`core/runguard.py`): stubbed for every test, because a test that calls `engine-run` in-process would go on twice. The guard's own tests run it in a process of their own |
| import (`tests/policy/test_imports_alone.py`) | a module of `src/rsched` that imports only after another one has |
| layers (`tests/policy/test_layers.py`) | an import from a package above; `layers_known.json` only shrinks |
| size (`tests/policy/test_file_size.py`) | a file over 500 lines in `src/` or `static/`; `size_ratchet.json` only shrinks |
| prose (`tests/policy/test_prose_history.py`) | dates, run ids and version history in the docstrings and comments of `src/`; `prose_history.json` only shrinks |
| tools (`tests/policy/test_quality.py`) | a finding of ruff, mypy or vulture over the full repository, or a stale lock file |
| prompt budget (`tests/engine/prompt/test_prompt_budget.py`) | growth of the always-on contract; `prompt_budget.json` beside it holds the ceilings |
| exports (`tests/console/test_static_imports.py`) | a new `static/` export nothing imports; `static_export_ratchet.json` only shrinks |
| declared vocabularies (`tests/policy/test_declared_vocabularies.py`) | a wrong-turn `reason`, a hook `delivery` or a hook-point name a call site passes that its tuple does not declare. The three writers are best-effort or lenient by design, so the check is on the call sites, read off the source |
| seams (`tests/policy/test_one_jail_seam.py`, `test_one_git_seam.py`) | a second way to start a routine's code or to call git. **A new module that starts a process needs a row in `STARTS_A_PROCESS`**, saying what it launches |

A ratchet is lowered with its file's `--update` command, which refuses to raise it; a row of
`layers_known.json` is deleted by hand. Only the prompt budget's ceiling may ever be raised: by hand, with
the reason in the commit.

**Double conformance** has two rules. A double is written from the same misreading as the caller it
tests, so the two agree with each other and with nothing else:

1. Every attribute a double assigns must exist on the class it stands in for: `loop`, `ctx`, `budgets`,
   `transcript` or `routine`. The real surface is read with `ast` from the class, its base, its methods
   and what other modules under `src/` attach to it (`tests/support/double_survey.py`).
2. A `SimpleNamespace` that a real `endpoints/` or `engine/` dataclass would have been built from is a
   violation, because the field it leaves out is the one production reads next. A scripted endpoint
   returns a real `Completion`.

Its minimum counts keep a detector that finds nothing from passing: widen the recognised shapes, never
lower a count. The same holds for a util call's context, whose server half is a real `ServerConfig`
(`call_server`, `tests/support/util_call_ctx.py`), so it owes every field by construction.

`uv run ruff check` and `uv run mypy` are green in every commit. Ruff selects every rule, and each ignore
in `pyproject.toml` carries its reason. `uv run pre-commit install` wires the gates into git.

## The release gate

`deploy/gate/candidate_gate.py` decides whether a candidate tree may merge. Its `--help` is the reference for
verdicts and exit codes.

```
python deploy/gate/candidate_gate.py ROOT quality|tests|release [--from quality|fast|ui] \
    [--detach] [--python BIN] [--lock-wait S]
python deploy/gate/candidate_gate.py ROOT status --stamp STAMP [--wait S]
```

`quality` is ruff and mypy, `tests` is one pytest selection, `release` is quality, then the fast suite, then
the browser suite, with one serial re-run of what a stage failed. Every pytest runs under
`flock /tmp/rsched-gates.lock`; hold the same lock for any browser run of your own, because two at once
exhaust the host's memory.

- **Run the main checkout's copy against a worktree**, so that no candidate is judged by a gate it edited.
  The merge holds a stamp to that.
- **Evidence** (logs, progress ledgers and the `<stamp>.result.json` the merge reads) lands in the main
  checkout's `.audit-wt/.gate-evidence/`, whichever copy ran; `AUDIT_GATE_EVIDENCE` overrides that. The
  result file is written whole or not at all.
- **A verdict identifies the bytes it judged**: the head commit, the dirty paths, the gate script's hash and
  the stages that ran. Commit and dirty paths are read before the first stage and again at the end. A tree
  that moved meanwhile, or that git could no longer read, is `red`: no stage judged what it now holds.
- **After a red, restore first.** A release over the same tree is refused while the changes of its last red
  are still in it (`tests/deploy/test_gate_restore.py`). A red that was meant, to prove a test, is run with
  `tests --red-first`.
- `gate_progress.py` is the pytest plugin every stage loads, and `gate_evidence_fold.py` reads the evidence
  back. `tests/deploy/test_candidate_gate.py` and its neighbours pin all three.

## The merge

`deploy/merge-to-main.py` is the one path a green candidate takes to `main`. The gate lock serializes
the test runs; this serializes the merges of every writer that ships to this main (`self-audit`,
`scheduler-builder`, the operator's sessions). `plan` and `merge --dry-run` read local refs only and
write nothing: no fetch, no rebase, no lease.

- **One merger at a time**, behind `/tmp/rsched-merge.lock`, deliberately not the
  gate lock: a candidate still under test must never block one ready to land. Every
  check that reads `main` is run again once the lease is held and `origin` is fetched, so a
  main that moved while a merger waited is seen. An `origin/main` holding commits the local
  `main` lacks, a `main` that already holds the candidate, and a `--tree` holding another
  branch are each refused before anything moves.
- **The merge is all or nothing.** A rebase that conflicts is aborted. If the push fails,
  local `main` and the candidate branch are put back where they were, so the retry with the
  same stamp lands the same number. A push git reports as failed is checked against `origin`
  first, because a connection can drop after the push arrived: that one landed. Only a push
  that left but cannot be read back from `origin` is reported without being undone.
- **An interrupted merge says what it left.** SIGTERM, SIGHUP and SIGINT count as a failure of
  the step they arrive in: the running git call and everything it started is ended and waited
  for, the same put-back runs (a second signal does not cut it short), the lease is released
  last, and the exit is 1. If the push had started, `origin` is asked first. When it holds the
  release, the line says LANDED and `main` stays; when it does not answer, the line says
  UNKNOWN and nothing is undone: read `origin`'s main. SIGKILL or a power loss puts nothing
  back. Then compare `main` with `origin/main` after a fetch, and look for a rebase in progress
  and a numbering commit on the candidate, before merging again.
- **What the push carries** is the landed commit and whatever local `main` already held below
  it. The stamp covers the candidate, not commits someone made on local `main` and never pushed.
- **The merge assigns the version.** A candidate is exactly one release: its CHANGELOG adds
  one `## [x.y.z] — YYYY-MM-DD` header on top of the headers its base holds and changes none
  below it; a candidate adding none, several, or editing a shipped one is refused. The number
  that lands is the next minor above main's own newest header, written into that header (with
  the landing date) and into `__version__` by a commit of the merge's own, so a taken number
  is never a conflict anyone resolves by hand. The one exception is a release that opens the
  next major: a candidate whose own header is `N+1.0.0` while main's newest is `N.y.z`, with
  `__version__` saying the same, keeps that number. Any other major is refused, and after a
  major lands the next release is its next minor again.
- **The re-gate owed is classified, never judged**, from file names alone. `prose` owes
  nothing and is only a text file at the repository root other than `CHANGELOG.md` and
  `CLAUDE.md`: the suite reads those two and everything under `docs/` as data. `tests` is
  leaf `test_*.py` modules, which owe `quality` plus the stage that runs them: `fast`, or
  `ui` for a module under `tests/ui/`. Everything else is `source` and owes all three: `src/`,
  `static/`, `docs/`, a conftest, a builder module in `tests/support/`, the config. A rename
  counts as both of its names, so a source file renamed into prose is still source.
- **What main gained under the candidate** is every file main changed since the candidate's
  base, including a file both sides changed: the stamp judged the candidate's version of it,
  never main's. Anything but `prose` there is refused with the way through named: rebase
  onto main, re-gate, merge with the new stamp. Every release rewrites `__version__`, so a
  main that gained a release always owes that.
- **A stamp must cover the bytes that merge.** It is accepted only when all of this holds:
  - its result says `green`, or `flaky`, which only the gate may declare;
  - it judged this tree, and the tree was clean. An unreadable git status is unknown, never clean;
  - the gate script `main` itself holds wrote it. The recorded hash is compared with `main`'s copy;
  - the gated commit is the branch's head, or is followed only by free prose and this merge's own
    numbering commit;
  - it ran every stage the candidate's own delta owes. So neither a `quality` stamp nor a
    `release --from ui` resume qualifies a source merge.
- **The class, the stamp and the answer go into the merge commit's trailer**, so which verdict covers
  which bytes stays answerable later.

`deploy/post-commit` warns when a commit is made on `main` without that trailer. A release lands as a
fast-forward, which makes no commit and runs no hook, and the merge's own numbering commit carries the
trailer, so only a bypass is named. It warns and never refuses: the commit already exists, and a failing
hook would teach writers to disable it (`tests/deploy/test_post_commit_hook.py`). A checkout people commit
in needs the hook as a link, which cannot go stale:
`ln -sf ../../deploy/post-commit .git/hooks/post-commit`.

## Checking an instance

The suites test the code. These commands look at a configured instance (`uv run rsched <command> --help`):

- `rsched validate` checks every routine's config, recipe prose and setup surface. A row that blocks or a
  recipe contract defect fails it; the rest is reported.
- `rsched lint` checks the library.
- `rsched drain` before a deploy and `rsched postdeploy` after it: [contracts](contracts.md#restarting).
- `rsched gate-replay` and `rsched rule-replay` run the deterministic gates, or a candidate rule text, over
  archived runs ([rule assists](rule-assists.md), [run analytics](run-analytics.md)).
- `rsched reports --wrongly-settled` lists the report rows somebody other than their owner disposed of. It
  is a read: nothing re-opens.
