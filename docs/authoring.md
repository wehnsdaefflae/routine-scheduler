# Authoring library building blocks

Everything routines are built from lives in one git-backed **library** (the Library page):
utils, workflow patterns, rules, permissions, playbooks and settings patterns. This guide shows
how each is written, and how the routine a pattern becomes looks on disk. Every kind is a small
file with a machine-read header and a human-read body, checked when it is saved and versioned
in the library repository. Every example on this page passes the check it names.

| Kind | File in the library | Checked by |
|---|---|---|
| Util | `utils/<name>/main.py` | `utils/headercheck.header_problems`, then the util's own `--selftest` |
| Workflow pattern | `workflows/<slug>.py` | `lint/workflows.py` |
| Rule | `rules/<slug>.md` | `lint/documents.lint_rule_text` |
| Permission | `permissions/<slug>.md` | `lint/documents.lint_permission_text` |
| Playbook | `playbooks/<slug>/MAIN.md` | `lint/documents.lint_playbook_text` |
| Settings pattern | `patterns/<slug>.yaml` | `lint/library.lint_patterns` |
| A routine's recipe | `main.md`, `stages/*.md` in the routine | `lint/recipe.py` |

`uv run rsched lint` runs the library checks over the whole library. `uv run rsched validate`
checks each routine's configuration, recipe and setup.

## Utils — how routines run code

A util is a self-contained PEP 723 Python script that any routine calls with the `util` action
and that you can run yourself as `gu <name> …`. The util catalog is a routine's toolbox. The
`shell` action is the escape hatch for a command a routine runs once; anything it runs twice
belongs here.

The docstring header is the only machine-read surface. The engine, the catalog and the
Settings page all parse it:

```python
# /// script
# dependencies = []
# ///
"""dir-tree — list a directory tree to a bounded depth.

usage: gu dir-tree ROOT [--depth N] [--max N] [--json]
calls: (none)
secrets: (none)
tags: files, listing, meta
net: none
fs: roots

The routine-safe replacement for `ls`/`find`: prints each entry as an indented name.
"""
```

| Line | Required | What it declares |
|---|---|---|
| First line | yes | `<name> — <one-line summary>`: the catalog entry a routine sees. |
| `usage:` | yes | The exact invocation. A util with several verbs lists one form per line directly under it; the block ends at the first blank line or the next header key. The whole block is what a routine is shown before it calls the util and after a call fails. |
| `tags:` | yes | At least one tag; the catalog groups and filters on them. |
| `net:` | yes | `outbound` or `none`. A util declaring `none` gets no TCP at all. |
| `fs:` | yes | `none`, `roots` (the run's granted folders, for a util acting on paths its caller supplies), or `rw <path>` / `ro <path>` for a private store. The declaration only narrows what the run already holds. |
| `secrets:` | when it reads one | The environment variables it needs. Only declared secrets are injected, and the code is read for credential-shaped variables it does not declare. |
| `calls:` | when it execs one | The sibling utils it runs through `gu <name>`, as comma-separated slugs. Secrets, network and filesystem need are resolved over this tree, so an undeclared call runs without its callee's needs. Prose on this line is refused. |
| `ingests:` | optional | The kinds of outside content its output carries: `web`, `mail`, `chat`, `news`, `docs`, or `none`. |
| `informational-exits:` | optional | Non-zero exit codes that are an answer and not a failure. Such a code does not count as a repeated failure, names no friction signature, and is not charged against the caller's process-overhead share — it is the one way a tool says "this exit means what I documented it to mean". |

A `secrets:` entry takes two markers. A trailing `?` makes a secret optional: it is withheld
without a prompt when it has not been granted, because a degraded call beats a stalled run. A `?`
also wins over a required declaration in a util this one calls, since only the caller knows
whether it takes that path. An
`@verb` suffix binds a secret to one verb (`DEEPL_API@credentials`), so it is injected only
while that verb runs; repeat the name to bind two verbs. The verb vocabulary is the util's own
`usage:` block, and a binding to a verb the block does not list is refused at save. The running
verb is the first argument and nothing else, so a call that leads with a URL names no verb and
every bound secret is withheld; the observation says which.

Beyond its declared secrets a util is given three things: a `PATH` that resolves `gu
<sibling>`, `GLOBAL_UTILS_HOME` naming the library, and `RSCHED_UTIL_TIMEOUT_S`, the deadline
this call has. A util that waits on something slow reads the deadline and sets its own shorter
timeout, so it can report what it captured. One that outlives the deadline is terminated with
its process group, first with SIGTERM and 30 seconds later with SIGKILL, and keeps only what
it printed. An abort of the run ends a util the same way (exit 130), so state worth saving is
saved in a SIGTERM handler.

A util reaches the library through two gates. `header_problems` judges the header above; the
`gu` dispatcher enforces the same declarations when a util runs (`gu lint <name>`), and
`tests/seeds/test_dispatcher_header.py` holds its copy of the parser equal to the engine's. Then the
util's `--selftest` must pass, fully offline. The candidate is staged inside the library under
a throwaway `staging--` name, selftested there, and written to `utils/<name>` only if it
passes (`execution/utils_stage.py`). No routine can reach an untested script, and a failed
attempt needs no rollback because the library never changed. It is staged inside the library
because a selftest may call siblings through `gu`.

Whether a routine may write utils is its `write_util` and `revise_util` capabilities, which
the `util-authoring` permission presumes. Its `confirm` dial decides when you are asked:
`always`, `creations` (new utils ask, revisions are autonomous) or `never`. A revision that
widens what a util reaches (a new secret, network, a new callee, more filesystem) is asked
about whatever the dial says. A util you deleted from the library is never recreated silently:
the write is refused and the routine asks first ([Sandboxing](sandboxing.md)).

## A routine's own scripts

A routine may keep scripts of its own in `scripts/<name>.py` and run them with the `script`
action. A script is tooling for a step that needs no judgment: counting, polling, a state
update repeated the same way every run. It is never a second interpreter of the task; it has
no model channel and cannot ask you.

A script carries a docstring header of the same form as a util's. It runs in the run's own
jail, with the folders the run's file actions reach, so it needs no `fs:` line. It is handed
only what the header declares: `secrets:`, `net:`, and `calls:`, the library utils it may
exec. A script that declares no `calls:` gets no handle on the library.

```python
"""outcome — the papers on the reading list, counted from the list itself.

usage: outcome
       outcome --selftest
tags: outcome
net: none
secrets: none
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

LIST = Path(__file__).resolve().parent.parent / "state" / "reading-list.md"


def count(text: str) -> int:
    """One list item per paper."""
    return sum(1 for line in text.splitlines() if line.startswith("- "))


def main() -> int:
    if "--selftest" in sys.argv:
        assert count("- a\n- b\nnot an item\n") == 2
        return 0
    text = LIST.read_text(encoding="utf-8") if LIST.is_file() else ""
    print(json.dumps({"papers_listed": count(text)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

Three rules are specific to scripts:

- The header lives in the docstring. An engine key written inside a PEP 723 block (`# secrets
  = [...]`) is never read, so the `script` action refuses such a script and says where the
  key belongs.
- A script that declares PEP 723 `dependencies` runs on a virtual environment the routine
  owns (`scripts/.venv`); one without runs on the daemon's interpreter.
- `scripts/outcome.py` is special: the engine runs it after every run's last turn and records
  the JSON object on its last output line as the routine's outcome reading. It gets no secret
  and one minute.

### What a script may use of the scheduler

A script can import `rsched.api`: the scheduler's defaults and vocabulary, its config readers, its
run and usage readers, and its writer of the change contract. One header line asks for it:

```python
"""defaults — list the budgets a routine.yaml may leave out.

uses: rsched-api
net: none
"""

from rsched.api import DEFAULT_BUDGETS

print(DEFAULT_BUDGETS)
```

The line makes the jail mount the `rsched` package of the engine that is running the script,
read-only. The script names no path and no interpreter. If it also declares PEP 723
`dependencies`, it gets a second environment (`scripts/.venv-api`) that holds the script's
packages and can import the engine's; a package the engine also uses is held to the engine's
version, and a conflict fails the build with uv's message. The line adds code, never data: a
reader still opens only files the routine's own roots cover, and needs a read root for the
instance's config, its usage stream or another routine's folder.

**The decision.** The surface is one package with a recorded shape, reached by a header line,
because a declaration can be seen on the routine page, checked, and turned into exactly one more
read-only mount. The engine's own package is mounted and not a copy, so the API is always the
version that runs the script.

**What was rejected.** An exported path to the engine's interpreter: each script would still
re-execute itself by hand, and nothing would show which ones do. A util answering in JSON: a
second surface to keep equal to the first, with neither types nor constants. Mounting the package
for every script: imports nobody declared are what made scripts break unnoticed. `PYTHONPATH`: it
reaches the utils a script calls, which run on other interpreters. The engine instead starts the
script through a small file of its own (`execution/apistart.py`), which loads `rsched` from the
engine's folder before the script runs. The gate starts `scripts/admit.py` the same way.

What it offers, version `2.0` (`API_VERSION`):

| Name | What it is |
|---|---|
| `API_VERSION` | `<major>.<minor>` of this surface |
| `DEFAULT_BUDGETS`, `DEFAULT_PERMISSIONS`, `DEFAULT_CAPABILITIES`, `DEFAULT_RULES`, `DEFAULT_DELIBERATION`, `DEFAULT_LADDER`, `DEFAULT_TURN_INTERVAL`, `DEFAULT_ROOT_CHECK`, `DEFAULT_ISOLATION` | what a routine.yaml that leaves the key out means |
| `DEFAULT_CONTEXT_TOKENS`, `DEFAULT_MODEL_MAX_TOKENS` | the limits of a model nobody measured or typed |
| `MODEL_KINDS`, `ROUTINE_MODEL_ROLES`, `DECISION_ROLES`, `UNCENSORED_OFF` | the model roles, and the word that turns referral off |
| `EFFORT_LEVELS`, `DELIBERATION_LEVELS`, `LADDER_KEYS`, `TUNING_KEYS`, `MIN_OVERSIGHT_TURNS` | the words and floors of those settings |
| `ENDPOINT_KINDS`, `NATIVE_MM_KINDS`, `KEY_VAR_DEFAULTS` | the endpoint kinds, which take images natively, and the name of each one's key variable |
| `CONFIG_CONSTANTS` | every config constant offered here (the names in the five rows above) in one read-only mapping, name to value, so a script that audits them need not guess which exports are config. Every value is a number, a string, a boolean, or a list, tuple, dict or set of those: `json.dumps(dict(CONFIG_CONSTANTS), default=sorted)` renders them all; without `dict(…)` it renders only the names |
| `ACTION_KINDS`, `kind_prose` | every action kind, and what a run is told one is for |
| `HEALTH_EVENTS`, `HealthEvent` | the health stream's events and what each means |
| `SIGNALS`, `Signal` | what a change is judged by |
| `TASK`, `PROCESS`, `FRICTION`, `BY_RULE`, `OVERHEAD_THRESHOLD` | the four buckets a turn falls in, and the process share that counts as too much |
| `load_routine`, `RoutineConfig` | a routine's settings as the engine reads them, with the problems found |
| `load_tuning` | a routine's `tuning.yaml` |
| `load_server_config`, `ServerConfig` | the instance's config, every token and key blank |
| `role_default_model` | the instance's model for a role no routine sets |
| `resolve_model`, `resolve_role`, `ResolvedModel` | the model behind a catalog name, and the models behind a role in fallback order |
| `allowed_actions` | the action kinds a routine's settings let its runs take |
| `effective_settings` | every setting of a routine's `capabilities:` at the value the engine enforces, one the block leaves out included |
| `reservations`, `Reservations` | which of the library's permission documents reserve which util, verb and action |
| `run_events` | one run's transcript, plain or rotated |
| `classify_action`, `run_overhead` | the bucket of one action, and the counts of a run |
| `run_frictions` | what went wrong in a run, by signature |
| `usage_runs`, `fold_legs`, `run_signals` | the usage stream by run, the folding of a resumed run's legs, and a run's signals |
| `judge_change` | whether the runs after a change are better than those before |
| `routine_health` | a routine's runs by recipe version, and whether it regressed |
| `cache_gap` | what a prompt cache that went cold between fires cost |
| `write_contract` | file a change contract under a routine's `state/changes.jsonl` |

A reader raises `PermissionError` for a file that exists and the script may not read, where the
daemon's own readers would answer "nothing there"; the three `load_…` functions name it among the
problems they return instead. A model's limits come back as None when the
instance's record of them cannot be read.

**Not offered**, and what a script does instead:

- Calling a model, the endpoint registry, OAuth, the secrets store, any credential: call a util
  that declares the secret, on the `calls:` line.
- Starting, stopping or answering a run, and anything the running daemon knows: the recipe's own
  actions, or the HTTP API through a util.
- The web app, the jail's own profile, the util runner: these are the scheduler, not facts
  about it. A script that tests a CANDIDATE scheduler imports it from its checkout, and declares
  `uses: scheduler-source`. That hands it nothing and exempts it from the check below; the
  routine page shows the exemption. Developing the scheduler stays outside this API.
- Writing any other record: `routine.yaml` is changed by proposal, and the engine writes the rest.

**What you may rely on.** Within a major version no name goes away, no signature or field changes
its meaning; new names raise the minor. A removal raises the major and has a CHANGELOG line. The
daemon loads code only when it starts, while a script reads the package from disk when it starts,
so after a release lands and before the restart the two can differ. A deploy that drains first
never lets a run see that; otherwise `rsched.api` warns on stderr, naming both versions.

**The check.** The routine page's setup list and `rsched validate` name a script that imports
anything else of `rsched`, puts a folder on `sys.path` to import it, names the engine's
environment by path, or uses the API without the line. It is a note, and the script still runs.
`rsched lint` reads the library, whose utils run on interpreters of their own and cannot hold
the API.

## Workflow patterns — control flow as a Python file

A pattern depicts a routine's control flow and is never executed. It is read with `ast`, and
when a routine is created the system model applies it to the task and writes the routine's own
`main.md` and `stages/`. Python is the notation because branches, loops and error handling read
better as code than as prose.

A complete pattern, saved as `workflows/watch-a-feed.py`:

```python
"""Watch a feed — report what is new since the last run.

A PATTERN, not a program: the run acts it out in engine actions and never executes it.
"""

from routine.params import (
    FEED,       # str — where new items arrive
    DIGEST,     # str — the file under state/ the routine keeps
)
from routine.actions import read_file, write_file, util, finish
from routine.state import phase    # the cross-run phase (state/phase.json)

META = {
    "name": "Watch a feed",
    "slug": "watch-a-feed",
    "description": "Read one feed, keep what is new since the last run, report it.",
    "when_to_use": "A standing 'tell me what is new at this source' instruction where nothing "
                   "is changed out there.",
    "version": 1,
    "tags": ["watch", "report", "research"],
    "includes": ["ask-policy", "web-research"],
    "tools": None,
}

PHASES = ["bootstrap", "steady"]

DONE_WHEN = [
    "d1 · gather — the feed was read, or recorded as unreadable with the reason",
    "d2 · report — the digest lists each new item once, newest first",
]

CHECKS = [
    {"path": "state/seen.json", "check": "written_this_run"},
]


def main():
    """One run of the routine."""
    if phase.current() == "bootstrap":
        bootstrap()
    items = gather()
    if not items:
        return finish("ok", "Nothing new; the feed was read.")
    report(items)


def bootstrap():
    """Create the digest and the record of what was seen, on the first run."""


def gather():
    """Read the feed and keep the items not seen before."""


def report(items):
    """Rewrite the digest, newest first, and record what was seen."""
```

What the linter holds a pattern to:

- **`META`** is a literal dict with `name`, `slug`, `description`, `when_to_use` and
  `version`. The slug is kebab-case and equals the file name. `tags` holds at least three.
  Every rule in `includes` must exist in the library. `version` is bumped when the
  instructions change; a routine records the version it was built from.
- **`tools`** is `None` for every action kind, or a list restricting them (`finish`,
  `report` and `list_models` are always allowed). It must cover the pattern's `from routine.actions import`
  line: the engine narrows the schema to `tools`, so an imported kind the list excludes would
  describe a channel the run cannot use.
- **`from routine.params import …`** names the parameters the creation conversation must
  settle for a concrete task, with type and meaning in the trailing comment. The imports
  resolve to nothing.
- **`PHASES`** names the cross-run progression. A routine records its phase under the `phase`
  key of `state/phase.json`, which is what the state digest reads. A phase is a lifecycle
  value set at a milestone (bootstrap to steady), never a cursor through the stages: the
  engine already marks the stage a run is in when it reads `stages/<name>.md`.
- **`DONE_WHEN`** names what one finished run leaves behind, one `"d<n> · <step> — <outcome>"`
  line each, numbered d1, d2, … in order, the step being a function of the pattern.
  Decomposition turns it into the routine's `## Done when`, in the task's words and with the
  person's own. Every finish accounts for each line, so write outcomes a transcript can show,
  each able to be honestly "not due" on a run where it does not apply. A pattern tagged `meta`
  serves a person in the loop and owes none.
- **`CHECKS`** is optional: the stage exit checks a routine built from the pattern is born
  with. A check is `written_this_run` (keys `path`, `binding`) or `state` (keys `path`, `key`,
  `equals`, `binding`); the path is relative and inside the routine. Decomposition places each
  check on the stage that produces its path. Only paths every routine of the kind writes
  belong here.
- **`main()`** is the per-run control flow, with one function per step. The functions `main()`
  calls, in call order, are the steps; each one's docstring is that step's detail.
- There is no end-of-routine literal. Whether a routine ever finishes for good is its
  operator's finish line (`runs/finishline.py`), set on the routine's page or proposed at
  creation. A pattern for a job with an end says so in its `when_to_use`.

The Library editor shows the linter's findings as you save. A pattern is also drafted when a
person picks `generate` while creating a routine; it lands in the same library under the same
lint. No run drafts one on its own initiative.

## The routine a pattern becomes

A routine is a directory. Its recipe is `main.md` plus the stage modules it routes to, and its
configuration is `routine.yaml`, which only the operator changes. A minimal routine that
`rsched validate` passes:

```yaml
name: Reading list
slug: reading-list
description: Keeps a reading list of new papers on agent evaluation
enabled: true
schedule:
  cron: 30 6 * * 1-5
  tz: Europe/Berlin
workflow:
  library_slug: general-task
permissions: []
rules:
- ask-policy
- web-research
capabilities:
  runs: last
budgets:
  max_turns: 40
  max_wall_clock_min: 30
outcome:
  principal: the operator
  measures:
  - id: papers_listed
    label: papers on the reading list
    kind: count
    better: higher
```

```markdown
---
name: Reading list
slug: reading-list
---

## Run flow

1. **gather** — read `stages/gather.md`: collect what is new since the last run.
2. **rank** — read `stages/rank.md`: rewrite the list, newest first.

## Phases

Track the current phase in `state/phase.json` as `{"phase": "...", "note": "..."}`.

- bootstrap
- steady

## Done when

- d1 · gather — every source was read, or recorded as unreadable with the reason
- d2 · rank — `state/reading-list.md` lists each new paper once, newest first, with a one-line take
- d3 — the run's summary opens its `**Work:**` part with the outcome as scripts/outcome.py counts it: papers_listed

## Never

- list a paper whose abstract was not read
```

What `validate` holds it to:

- **Stages route both ways.** Every `stages/<name>.md` a recipe file names must exist, and
  every stage module must be named by another recipe file. The example needs
  `stages/gather.md` and `stages/rank.md`.
- **`## Done when` has one shape.** A line is `- d<n> · <stage> — <outcome>` or `- d<n> —
  <outcome>`, and a stage it names is a module of this recipe (`library/donewhen.py`).
- **The routine declares an outcome.** `outcome:` names who the results are for and up to six
  measures, and one Done-when line names a measure by id. The script in the previous section
  is this routine's `scripts/outcome.py`. A recipe of process lines only could be met in full
  by a run that produced nothing ([Rules, permissions & capabilities](rules-permissions.md),
  "The outcome row").
- **A held permission's capabilities are switched on.** A routine holding `util-authoring`
  without `write_util` and `revise_util` among its capability actions fails. A `routine.yaml`
  that leaves `permissions:` out holds the default set, so the example says `permissions: []`.
- **A script the recipe names exists**, and a gated action kind it names in backticks is one
  the routine's capabilities enable.

A key `routine.yaml` leaves out takes its default, and an invalid key is reported as a problem
line while its default applies. `rsched scaffold` writes every key, so a routine's file says
what the routine is from its first line. The named starting points for those values are the
library's settings patterns ([Patterns](patterns.md)).

## A contract names only the task

A pattern's `DONE_WHEN`, a recipe's `## Done when` and the steps both describe are the
routine's contract. Every finish accounts for each Done-when line, so a line about the run's
own record buys bookkeeping on every run and delivers nothing. The process record is the
engine's: it files each run's account from the finish summary into `LEDGER.md`, marks the stage
a run is in when it reads a stage module, and files the `note` side field. Hence:

- No step whose job is recording the run: no log step, no ledger write or rotation, no phase
  write between stages, no orient step that reads the whole ledger. The state digest carries
  what the last run left.
- A `state/` file holds the product, or something the task needs across runs (what was already
  seen, the phase). A state update repeated the same way every run is a `script` call.
- Every Done-when line names what the work produced or established. It never names a ledger
  entry, a phase, memory or notes write, an advance of a marker as such, or what the finish
  summary must contain. The outcome line naming `scripts/outcome.py`
  (`authoring/outcome_contract.done_when_line`) is the task by definition.

The generator is the cause, so the rule is stated in its two prompts: `taskcontract.PATTERN_CONTRACT`
in `draft.FORMAT_SPEC` and `taskcontract.RECIPE_CONTRACT` in `decompose_prompts.SELF_CONTAINED`.
Its defects have a fixed vocabulary, so a machine check backs it (`library/taskcontract.py`):

| Where | What is refused |
|---|---|
| `lint/workflows.py`, on a library pattern | An import of `ledger` from `routine.state`, a sentence telling a run to write or rotate the ledger, and a `DONE_WHEN` line naming the run's record in any clause. |
| Decomposition | A generated recipe whose Done-when line is about nothing but the run's record, or which tells the run to write the ledger. The payload is invalid and is asked for again. |
| `rsched validate` | Both of those in a routine's recipe, as `FAIL  recipe ·` rows. A Done-when line that names a record in only some clause is a `NOTE  recipe ·` row: it still names a task outcome. |

The vocabulary leaves out `state/` files and a lower-case "the ledger" on purpose. A
watchlist or an evaluation ledger's rows are product, and no word list can tell them from
bookkeeping.

## No named utils — a recipe says WHAT, never which tool

A workflow pattern, a recipe, a rule and a playbook describe the work. None of them names a
util or shows a util's flags. They name the capability a step needs ("fetch the page", "run
the repository's test suite", "publish the site") and the run picks the tool. A run is shown
the util catalog in its prompt, finds a util for a need with the `util` action's `search`
verb, and reads one util's summary and `usage:` block with its `list` verb. Which util worked,
and with which arguments, belongs in the routine's own memory, which is where tool knowledge
accumulates across runs. A tool named in a recipe goes stale the day it is renamed, and it
pre-empts the discovery that would have found a better one. Meta and maintenance routines are
not exempt.

The check (`lint/toolnames.py`) matches the call form, not a catalog of names: `gu <name>` and
the `util` action's `name=<name>`. It is asked in three places:

- Library lint fails a pattern, rule, permission or playbook that carries a call form.
- `rsched validate` reports one in a routine's recipe as a note.
- A recipe write is refused (`engine/files/recipeprose.py`). A `write_file` or `edit_file`
  that lands on `main.md` or a `stages/*.md` and introduces a call form returns the refusal as
  the write's own error, naming the tool it saw. Only a new call form is refused: an edit to a
  recipe that already breaches the rule goes through, because refusing the repair would be
  worse than the breach.

A recipe may name three things:

- The service or protocol the work touches: "the newsletters in the Gmail inbox", "published
  over FTP". A util that shares the name is a coincidence.
- A path named after the tool that writes it (`<repo>/.codemap/`), which is a task fact the
  recipe must state exactly.
- A library entry that is the subject of the work: the catalog entry being reviewed, retired
  or consolidated, a verdict naming its subject, or an export or sync that targets the
  library repository itself.

`state/` and `.memory/` are outside the rule: naming the tool that worked is what a routine's
memory is for.

## Rules — the general rules routines follow

A rule is principle prose: how to work, never what task to do.

```markdown
---
effect:
  with: appends what it changed, chose and rejected where the next run reads it first
  without: leaves only artefacts; the next run re-buys old lessons
  when: a routine that works one problem across runs
tags: [self-management, record-keeping, review]
---
# rule: decision-record — keep the reasoning the artefacts cannot carry

Read the record before you explore. Append one entry per run: what changed, why, and the
candidates you rejected with the reason.
```

The linter requires the `effect:` block (`with`, `without` and `when`: what holding the rule
changes, which labels the rule's control on the routine's page), at least three tags, the
heading form `# rule: <slug> — <summary>`, and no `requires:` or `grants:`, because a rule
grants nothing. A rule may declare `expects:` (an entity its prose presumes) and `assists:`
(its operative line, surfaced at the moment it applies; see [Rule assists](rule-assists.md)).

A rule is general by construction and has one copy. Routines hold slugs (`rules:` in
`routine.yaml`), read the prose with `read_rule` and apply it to their own case, so a revision
reaches every holder at its next run with no migration. Write for the routines you did not
have in mind. A rule that needs to name a util, a routine or a file has stopped being general;
that belongs in a recipe or a permission.

Which rules bind a routine is configuration, so only the operator changes it. The text is the
library's: the operator edits it on the Library page, and a routine holding the
`rule-authoring` permission may `write_rule` under its own approval dial (`rule_confirm`),
because a revision lands on every holder. No action deletes a rule: that would silently
unbind every holder, so a rule that should go is reported and the operator removes it.

## Permissions — conduct docs over enforced capabilities

A permission is the conduct half of the permission model; the enforced half is the routine's
`capabilities:` mapping ([Rules, permissions & capabilities](rules-permissions.md)). Its
`requires:` names the capabilities its instructions presume:

```markdown
---
effect:
  with: posts to Discord through the bot — by default to your agent channel
  without: reads the channel wherever the bot secret is granted, but never posts
  when: it has something you want pushed to your phone
tags: [communication, messaging, outbound]
requires:
  utils: [discord:send]
---
# permission: messaging-discord — post to Discord through the bot

The default channel is the operator's agent channel: a post there is a notice, never a
decision surface. A decision goes through `ask_user`.
```

`requires:` is mandatory (`requires: {}` when the document presumes nothing) and may name
only `actions` and `utils`, a util entry being a whole util or one verb of it. It never names
a setting such as `confirm` or `runs`: those are the operator's choice per routine. `effect:`
is required as on a rule, and the heading form is `# permission: <slug> — <summary>`.

The body is the document's whole contribution to a holder's prompt, cut on a line boundary
past 1,000 characters (`engine/prompt/capabilities.PERMISSION_NOTE_MAX_CHARS`). Write the
conduct first and keep it short.

## Playbooks — reusable conversation briefs

A playbook (`playbooks/<slug>/MAIN.md`, with optional detail files beside it) seeds a
conversation with a proven brief. Its front matter needs `slug`, `title`, a one-line `when`,
`axis` (what varies between uses) and at least one tag; its body needs an `## Instructions`
section, and by convention a `## Parameters` section listing its `{{named}}` placeholders. You
rarely write one from scratch: a conversation that went well is saved as a playbook, and the
system distils the brief from the transcript ([Playbooks](playbooks.md)).

## Settings patterns

A settings pattern (`patterns/<slug>.yaml`) is a named starting point for a routine's
configuration: a title, a summary, the workflow it is built on, when to use it, the questions
it asks at creation, and the settings themselves. A routine is read against the pattern it
follows as a reference, never as a layer: its own `routine.yaml` holds every value
([Patterns](patterns.md)).

See also: [Getting started](getting-started.md) · [Examples](examples.md) ·
[Rules, permissions & capabilities](rules-permissions.md) · [Sandboxing](sandboxing.md)
