# The test suites and the gates

How the fast suite, the browser suite and the quality gates run, and the floors they hold.
CLAUDE.md's Commands section is the short form.

## Where a test lives

`tests/` holds only its conftest. A test file sits in the folder of what its assertions read:

- `tests/<package>/` for one `src/rsched/<package>`; the tests of `engine`, `web`, `daemon` and
  `readmodels` are split again by the source sub-package. A test that drives a route, a command
  or a scripted run belongs to the area that serves it.
- `tests/ui/<page>/` for a browser test of one console page, or `shell`, `transcript`, `files`,
  `a2ui` or `components` under `tests/ui/` for what every page shares. `tests/ui/conftest.py`
  marks everything below it `ui`.
- `tests/console/` reads `static/` and `vendor/` as files; `tests/policy/` scans the tree for a
  convention and holds the ratchet files beside the test that enforces each; `tests/docs/`,
  `tests/deploy/`, `tests/seeds/` test those trees; `tests/harness/` tests the suite's own
  machinery; `tests/live/` is skipped whole without `RSCHED_LIVE_TESTS=1`.
- `tests/support/` holds every shared builder, imported by its bare name (`from helpers import …`).

No folder under `tests/` is a package: pytest runs with `--import-mode=importlib`, so two folders
may hold the same file name, and `tests/support/` may not hold one twice.

## Running it

- `uv sync` — install/refresh the venv, on Python 3.12: `.python-version` pins the host to the
  interpreter the engine image runs (`FROM python:3.12-…`, kept in step by `tests/policy/test_python_pin.py`);
  the suite refuses to start on another minor version — a host run on 3.14 once tested an
  interpreter production does not use
- `uv run pytest -q` — full suite (fast, no network; PARALLEL by default via pytest-xdist
  `-n auto --dist worksteal` in addopts, `auto` decided by `browsersource.auto_workers`: cores
  minus one, capped at `FAST_WORKERS` (4), and capped again by **the cgroup headroom there IS**
  (D291 — beside a live routine run the stage runs with FEWER workers instead of being refused,
  which is the trade the operator chose; an idle box still resolves to 4 and still costs 3,584 MB,
  so no gate pays wall clock for a coexistence nobody needs) — pass `-n0` for a serial run /
  debugging with `-s`. Every session first WAITS until
  BOTH the HOST's `MemAvailable` and THIS CONTAINER's own cgroup headroom cover its selection
  (`tests/support/memgate.py`, the ONE memory-admission module: the fast charge is DERIVED from the
  worker count — 930 MB controller + 610 MB per worker, rounded up to 256 MB, which re-derives
  the old 3,584 MB at four workers — 2,048 MB browser (read against the `uitest` cgroup alone),
  2,816 MB serial): on 2026-11-05 a gate started on a host with ~2 GB free and the global OOM
  killed a live run. It then WATCHES the session — a watchdog thread SIGINTs it once the
  cgroup's hold passes the charge plus 512 MB — and past `RSCHED_TEST_MEM_WAIT_S` it starts
  under that watchdog rather than exiting with no verdict (D295); `RSCHED_TEST_MEM_WAIT=0`
  switches the wait and the watchdog off. Every charge is a stage's MEASURED hold —
  `held_peak_bytes`, anon + swap — not an estimate; `NEED_MB`'s comment holds the table. Two conftest
  env knobs keep it honest AND fast: `RSCHED_SKIP_DOCS_BUILD` (the app lifespan's docs build
  — a to_thread task shutdown can only await) and `RSCHED_RETRY_BASE_DELAY` (endpoint retry
  LOGIC runs, the 1s/2s backoff clock doesn't); test_guides / test_with_retries_backoff
  clear them to pin the real paths. Single test: `uv run pytest tests/engine/loop/test_finish_turn.py -q`
  or `-k <name>`. Live endpoint smoke tests run only with `RSCHED_LIVE_TESTS=1`, as does
  `tests/live/test_live_judge.py` — every judge model in use (and `RSCHED_JUDGE_MODEL`, a candidate)
  scored against the person's labels in the judge eval set (docs/architecture.md).
  **Every run NAMES ITS SLOWEST ITEMS** — addopts carry `--durations 25 --durations-min 1.0`,
  so the tail is in every gate log and the only per-test cost the project used to record was a
  per-stage aggregate. The expectation they measure against is `pyproject.toml`'s own, beside
  `timeout = 300`: the slowest legitimate test takes "well under a minute", which leaves a
  299-second blind spot the deadline cannot see. F739 lived in it — a test polling to a
  one-minute ask timeout cost ~120 s of EVERY release gate until someone noticed by hand.
  Pinned by `tests/harness/test_suite_durations.py`.
- **The policy tests run FIRST and end a red session early** (`tests/support/policy_first.py`):
  `tests/policy/` is moved to the front of every selection that holds other tests too, and a
  policy test that fails for good stops the session with exit 2, because a tree that breaks a
  contract is going to be changed again. A selection of policy tests alone runs to its end, and so
  does one that names its tests by node id, as the gate's serial re-run does. Its
  scanners share ONE read of the tree (`tests/support/tree_index.py`).
- A test whose own clock is seconds — a stub that has to outlive a deadline, a real signal, three
  backup nights — carries `slow`: `uv run pytest tests/deploy -m "not slow"` is the quick half.
- **The BROWSER suite is opt-in.** `tests/ui/` drives the REAL console with Playwright over a
  stub runner (no scheduler, no engine, no LLM; see `tests/ui/conftest.py`). Its conftest marks
  the whole directory `ui` AND puts it in one `xdist_group`, and addopts carry `-m "not ui"`,
  because ~276 browser tests against ~2 150 fast ones is the difference between a two-minute
  gate and a thirty-minute one — and it
  is the thirty that decides whether the inner loop gets used. Three selections:
  `uv run pytest -q` (fast), `-m ui` (browsers), `-m ""`
  (everything — **what ships a release**).
  **The browser selections run in the `uitest` container, never beside the daemon**: the
  suite launches a Chromium per xdist worker (`tests/support/browsersource.py`), and run in the engine
  container it shared the daemon's 5 GiB memory cgroup — the kernel's OOM killer took the DAEMON
  eight times between 2026-10-22 and 2026-10-30, each time ending the container and orphaning
  every live run. `uitest` is the engine image in a cgroup of its own, mounting the checkout and
  a read-only browser cache and nothing live: `docker compose exec uitest
  /opt/rsched-venv/bin/python -m pytest -q -m ui`. The release gate reaches it from INSIDE the
  engine container through a spool (`deploy/uitest/`: the runner is the service's only process,
  `submit.py` streams a job back as if it ran in place, under the caller's own `flock`); a
  caller that can write that spool can already write the code the daemon imports, so it grants
  nothing. Every finished job also carries the PEAK of that container's own memory cgroup for
  its duration (`deploy/uitest/cgroupmem.py` reads it inside `uitest`, because the gate is in
  the engine container and cannot read a sibling cgroup; `submit.py` prints it as
  `uitest memory: {…}` after the job's output, and `deploy/DOCKER.md` says how to set
  `mem_limit` from a week of those peaks). That number says "this stage peaked at N GB of its
  M GB ceiling" and can NEVER say "no OOM occurred" — a restart starts a fresh cgroup, so only
  the host's `journalctl -k` settles that. To WATCH the suite, attach it to the `chrome` sidecar instead — engine container,
  `RSCHED_TEST_CDP=http://172.30.7.10:9222 RSCHED_TEST_BIND=172.30.7.2 BROWSER_CDP_TOKEN=…`, one
  worker, so its memory stays small. Whenever browser tests are in the selection, `tests/conftest.py::pytest_configure`
  switches xdist to `--dist loadgroup`, so that one group runs on ONE worker while the fast suite
  keeps spreading — three workers rendering into one headful Chrome is what the rerun shield had
  been absorbing. Still serialize any browser run under
  `flock /tmp/rsched-gates.lock`: two concurrent gates is the OOM this box has already hit once.
  EVERY UI change still gets exercised there — it is the safety net that lets the frontend be
  reworked boldly, and deselecting it by default only trades the safety for speed if the absence
  is LOUD. So every fast run ends by naming the suite it skipped, and says so pointedly when
  `static/` carries uncommitted changes (`tests/conftest.py::pytest_terminal_summary`). A suite
  that silently does not run reads exactly like a suite that passes.
  **An ABSENCE asserted before anything is present is vacuous.** `expect(locator).to_have_count(0)`
  placed right after `page.goto` passes against a page that has not rendered yet — so it passes
  with the defect fully in place, and the red-first harness is what catches it (F984's fourth
  test). Assert something that MUST be present first (the control, the row, the heading the
  absence is relative to), and only then the absence. The same applies to a `not_to_be_visible`
  on a selector that was never going to exist.
  **A SCREENSHOT from this container answers layout, never whether glyphs painted.** Sans-serif
  labels do not paint there — buttons and chips come out as blank boxes while monospace headings
  render normally, and it is neither a missing font nor the page (F990 measured every label's own
  text node as having real rendered width). So a blank control in a shot is not evidence of a
  defect, and a label-rendering claim is made by measuring the text node's client rect
  (`Range.selectNodeContents` → `getBoundingClientRect().width`) inside the test, never by
  looking. The image half of that is an engine-image change no run can apply.
  `tests/policy/test_imports_alone.py` is its IMPORT FLOOR: every module under `src/rsched/` is
  imported in a child process that has imported nothing else (batched over a few subprocess
  drivers, one fork per module), so a module that only imports after another one has been
  imported — a cycle waiting for the first process that starts differently — fails naming the
  module and its import chain. The run-gate kit is excluded with its reason in the test: it
  runs as scripts inside the jail with the kit directory on `sys.path`.
  `tests/support/production_guard.py` is the suite's SANDBOX FLOOR (session-scoped autouse): no test
  may write inside the live instance's data homes, and none may spawn this package's CLI —
  that child is a fresh interpreter that would load the production config. Never weaken it to
  make a test pass; a test that needs to write there is pointed at `tmp_path` instead.
  `tests/support/render_guard.py` is its RENDER FLOOR: every observation `executor.dispatch` or
  `route.dispatch_action` returns in a test is RENDERED, and a renderer that raises FAILS
  the test — the engine's own floor, which keeps a live run going, raises in the suite. A test
  of the result DICT proves nothing about the words the run reads: 0.410.0 tested three refusals
  that way and the first live one ended a run. A handler test past both seams renders its own.
  `tests/policy/test_double_conformance.py` is its DOUBLE-CONFORMANCE FLOOR: every attribute a test
  double ASSIGNS must exist on the class it impersonates (`loop` → `EngineLoop`, `ctx` →
  `RunContext`, `budgets`, `transcript`), read statically with `ast` over `tests/**/*.py` — never
  by importing them. F644 is why: `engine/oversight/ladder.py` dispatched through `loop.subs` where the
  real name is `loop.children`, and the ladder's tests passed because their fake loop defined
  `subs` to match the caller, so no rung judged anything for months. A double's attribute
  surface is authored by the test out of the same misreading that produced the caller, so the
  two agree with each other and with nothing else. `SimpleNamespace` stays the suite's double
  (410 of them) — the floor checks what they assign, bans nothing. A real attribute may be
  declared in any of FOUR places and the checker reads all four (class annotations, class
  assignments, `self.x =` in its own methods, and a COLLABORATOR's `loop.x = …` anywhere under
  `src/` — `_recipe_unlocked` exists only because `engine/loop/construct.py` assigns it), so
  `dir(cls)` is not the surface. Its `MIN_DOUBLES`/`MIN_SURFACE` floors make a detector that
  stops finding doubles red instead of passing vacuously: widen the recognised shapes, never
  lower a floor. The extraction (the `ast` reader both rules share) is `tests/support/double_survey.py`;
  that file is the reader, this one is the rules — the same split as
  `tests/support/class_survey.py` / `tests/console/test_static_class_contract.py`.
  Its SECOND rule runs the other way and F766 (0.448.0) is why: a `SimpleNamespace` the real
  dataclass would have CONSTRUCTED from the same keywords is itself the violation
  (`test_no_namespace_stands_in_for_a_real_dataclass`). The stand-in at
  `tests/engine/actions/test_write_util.py:92` assigned `parsed` and `text` — both REAL `Completion` fields, so
  the assigns-only rule was green — and the release broke on the field it OMITTED
  (`parsed_rest`, F754), which `engine/models/completion.py` had just started reading. No check of
  assigned names can see a field that is not there, so the rule removes the hand-built surface
  instead of policing it: **a scripted endpoint returns a real `Completion`, never a namespace
  shaped like one**, and the same goes for any `endpoints/`/`engine/` dataclass with a required
  field. Recognition is by SHAPE, so it needs no coverage list to maintain — which is the point:
  measured on this tree, 441 keyworded `SimpleNamespace(...)` sites in `tests/` yield 4 hits, 0
  false, and it found a site the defect report's own grep had missed. Scope is `endpoints/` +
  `engine/` and a claimable class needs ≥1 required field: over all 48 dataclasses under
  `src/rsched` the same rule flags 12 sites of which 8 are false, because a dataclass with no
  required field (`GrantPolicy`, 20 fields) matches any namespace at all. Its floors are on the
  scan's MACHINERY (`MIN_SCOPED`, `MIN_NAMESPACE_SITES`), not on its hits — zero hits is the
  healthy state, so a floor on hits would be a floor on the defect.
  Its THIRD rule is the CONFIG half of the same lesson and F1040 is why: the engine's per-call
  env reads (`engine/actions/exec_env._llm_env`, `_decision_env`, `_machine_env`) run before every util
  call and were hedged with `hasattr` on `ctx.server`, so a config-shape fault was answered with
  an empty catalog instead of raised. What those guards protected turned out to be eight
  incomplete `SimpleNamespace` stand-ins across six modules, never production — every caller
  passes the real ctx. A field list written by hand drifts the moment a field is added (the
  attempt that completed one still missed `decision_media_model`, which
  `endpoints/routine_env.decision_roles` reads), so **a util-call stand-in's SERVER half is a
  real `ServerConfig`**, which carries every declared field by construction. `tests/support/util_call_ctx`
  builds it — `_server(home, **over)` — and every such double calls that rather than listing
  fields of its own.
- `deploy/gate/candidate_gate.py` — the RELEASE GATE, the script that decides whether a
  candidate tree may merge: `python deploy/gate/candidate_gate.py ROOT quality|tests|release
  [--from quality|fast|ui] [--detach] [--python BIN] [--lock-wait S]`, polled with `ROOT status
  --stamp STAMP [--wait S]`; its `--help` is the reference for verdicts and exit codes.
  `quality` is ruff + mypy, `tests` is one pytest selection, `release` is quality → fast →
  the browser suite (through `deploy/uitest/submit.py`) plus one serial re-run of what failed,
  and every pytest it starts runs under `flock /tmp/rsched-gates.lock`. ROOT is the tree under
  test. Run the MAIN checkout's copy against a worktree, so no candidate is judged by a gate it
  edited — the merge holds a stamp to that. Evidence — logs, progress ledgers, and the
  `<stamp>.result.json` the merge step reads — lands in the main checkout's
  `.audit-wt/.gate-evidence/` whichever copy ran (`AUDIT_GATE_EVIDENCE` overrides); the result
  file is written whole or not at all. A verdict IDENTIFIES the bytes it judged: the head
  commit, the dirty paths, the gate script's own hash and the stages that ran. Commit and dirty
  paths are read BEFORE the first stage and again at the end, in `release`, `quality` and
  `tests` alike, and a tree that moved meanwhile — a commit, an edit, or a git status that
  became unreadable — is `red`: no stage judged the bytes it now holds. Beside it:
  `gate_progress.py`, the pytest plugin every stage loads, and `gate_evidence_fold.py`, which
  reads the evidence back. `tests/deploy/test_candidate_gate.py` pins the three in the fast suite,
  the identity checks through the gate's own modes over a throwaway repository.
- `deploy/merge-to-main.py` — the ONE merge path a green candidate takes to `main`: the gate
  lock serializes the TEST runs, and this serializes the MERGES of every writer that ships to
  this main (`self-audit`, `scheduler-builder`, the operator's sessions). `plan` and `merge
  --dry-run` read local refs only and write nothing — no fetch, no rebase, no lease.
  - **One merger at a time**, behind `/tmp/rsched-merge.lock`, which is deliberately NOT the
    gate lock: a candidate still under test must never block a candidate ready to land. Every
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
  - **The MERGE assigns the version.** A candidate is exactly ONE release: its CHANGELOG adds
    one `## [x.y.z] — YYYY-MM-DD` header on top of the headers its base holds and changes none
    below it; a candidate adding none, several, or editing a shipped one is refused. The number
    that lands is the next minor above main's own newest header, written into that header (with
    the landing date) and into `__version__` by a commit of the merge's own — so a taken number
    is never a conflict anyone resolves by hand. The one exception is a release that opens the
    NEXT MAJOR: a candidate whose own header is `N+1.0.0` while main's newest is `N.y.z`, with
    `__version__` saying the same, keeps that number. Any other major is refused, and after a
    major lands the next release is its next minor again.
  - **The re-gate owed is CLASSIFIED, never judged**, from file names alone. `prose` owes
    nothing and is only a text file at the repository ROOT other than `CHANGELOG.md` and
    `CLAUDE.md`: the suite reads those two and everything under `docs/` as data. `tests` is
    leaf `test_*.py` modules, which owe `quality` plus the stage that runs them — `fast`, or
    `ui` for a module under `tests/ui/`. Everything else is `source` and owes all three: `src/`,
    `static/`, `docs/`, a conftest, a builder module in `tests/support/`, the config. A rename
    counts as both of its names, so a source file renamed into prose is still source.
  - **What main gained under the candidate** is every file main changed since the candidate's
    base, including a file both sides changed: the stamp judged the candidate's version of it,
    never main's. Anything but `prose` there is refused with the way through named — rebase
    onto main, re-gate, merge with the new stamp. Every release rewrites `__version__`, so a
    main that gained a release always owes that.
  - **A stamp must cover the bytes that merge.** It is accepted only when its own result says
    `green` (or `flaky`, which only the gate may declare) over THIS tree, clean (an unreadable
    git status is UNKNOWN, never clean), written by the gate script `main` itself holds (the
    recorded hash is compared with `main`'s copy; a stamp from another copy is refused with
    "re-gate with the main checkout's `deploy/gate/candidate_gate.py`"), over a gated commit
    that is the branch's head or followed only by free prose and this merge's own numbering
    commit, and only when it RAN every stage the candidate's own delta owes — so neither a
    ten-second `quality` stamp nor a `release --from ui` resume qualifies a source merge, and a
    candidate that only adds a test module does not land on a stamp that never ran it.
  - The class, the stamp and the answer go into the merge commit's trailer, so which verdict
    covers which bytes stays answerable later.

  What makes the queue BIND rather than merely exist is `deploy/post-commit`: it warns when a
  commit advanced `main` without that trailer, because a path every writer MAY take orders
  nobody. The discrimination is the point — a release lands as a fast-forward, which makes no
  commit and so runs no hook; the merge step's own renumbering commit carries the trailer; and
  every item commit is made on its own branch. Only a commit made while HEAD is `main` without
  the trailer is the bypass, and the hook WARNS rather than refuses: it runs when the commit
  already exists, and a hook that failed one afterwards would teach writers to disable it
  (`tests/deploy/test_post_commit_hook.py`). This checkout's own commits are made by people and
  jailed sessions, so it needs the hook in its hooks directory, as a link that cannot go stale:
  `ln -sf ../../deploy/post-commit .git/hooks/post-commit`.
- `uv run ruff check` + `uv run mypy` — the strict quality gates (ruff runs `select = ALL`;
  every ignore in pyproject.toml carries its house-style reason). Both MUST be green in every
  commit; `uv run pre-commit install` wires them into git.
- `uv run rsched run-once <slug>` — execute one run from the CLI (slug under `routines_home`, or a dir
  path), streaming events. `--model kind=catalog-name` overrides a model role (catalog names, not endpoint:model pairs) and `--effort kind=level` a role's reasoning effort (effort is its own setting, `routine.yaml` `efforts:` — never a catalog row per level); `--quiet` drops the stream.
- `uv run rsched daemon` — scheduler + web UI in one process (what systemd runs).
- `uv run rsched validate | lint | scaffold <slug> --workflow … | abort <slug>[:<ts>] | drain | postdeploy | reports --wrongly-settled`
  — see `rsched --help`. `validate` checks every routine's `routine.yaml`, lints its recipe
  prose (`main.md`, `stages/`) AND reports its SETUP SURFACE (`setup/surface.py` joined with
  `setup/remedies.py`: what the held docs, bound rules and reserved utils still need, each
  unmet line ending in the remedy that settles it — a `blocks` row fails the command, a
  `warn`/`note` row is reported only — and so does a recipe CONTRACT defect, the one recipe
  finding that is not a phrasing: `FAIL  recipe ·`, see "A contract names only the task"); `lint`
  covers the library. `reports --wrongly-settled` reads the report LEDGER — the rows a
  non-owner disposed of before D182 closed that gate (`threads.disposed_by_non_owner`,
  R3246): id, sender, date and title, `--json` for one document. It is a READ, so no row
  re-opens and no verdict changes — the rows stay settled, deliberately; what was missing was
  the ability to ASK which ones they were. `engine-run` is internal
  (daemon-spawned). `drain` and `postdeploy` BRACKET A DEPLOY and are the only two commands that
  are about the instance rather than about its config: drain quiesces the box before the restart
  (F746), postdeploy checks the box AFTER it (R2428) — served build vs the checkout, the zone
  database's UTC entry, backup freshness, state-path ownership, and which instance answered —
  printing one line per check and appending one row to `.control/postdeploy.jsonl`. Exit 1 means
  ACT; a NOTE keeps it green. It exists because a deploy session is this project's highest-yield
  defect detector (nine of 2026-10-01's releases say "found while deploying") and was entirely unstructured: the checks are
  pure functions in `rsched/daemon/postdeploy.py` over inputs `postdeploy_probe.py` reads, so the
  checklist is testable without a live box.
