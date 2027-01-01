# Rules, permissions & capabilities

What a routine does beyond its task, and what it is allowed to do, is held in three sets. This page
says what each set is, who may change it, how a run asks for something it does not hold, and how the
setup surface reports what a routine still needs.

| set | what it is | where a routine holds it | who changes it |
|---|---|---|---|
| **Rules** | principle prose: when to ask, how to research, what to record | `rules:` in `routine.yaml`, a list of slugs; the text is the library's one copy | the set: you, or a run's patch you let through. The text: you, or a routine holding `rule-authoring` |
| **Capabilities** | the switches the engine enforces: gated action kinds, reserved utils, and a few settings | `capabilities:` in `routine.yaml` | you |
| **Permissions** | conduct docs: how to use a capability well | `permissions:` in `routine.yaml`, a list of slugs | you |

Rules shape how a routine works, capabilities bound what it may do, and permissions instruct it in
what it may do. No run writes `routine.yaml`, so no run can grant itself anything.

## The two permission layers and their cascade

A permission doc grants nothing itself. Its `requires:` names the capabilities its instructions
presume, and holding the doc switches those on. Enforcement then reads the capabilities alone
(`permissions/grantpolicy.py`), so a doc without its capability fails closed.

Every path in the console and the API that saves a mapping, creation included, raises it and then
floors it (`permissions/capabilities.py`):

- **Raise:** what a held doc requires is always on.
- **Floor:** a gated action or reserved util that no held doc requires is dropped. A doc that
  reserves a whole util covers any one verb of it; a doc that reserves one verb never covers the
  whole util.

So a gated ability is reached through its conduct doc, never bare. The settings in the same mapping
(the approval dials, the read depth, the reminder and job layers) are yours, and the floor keeps
them whatever docs are held.

A file changed any other way, such as a hand edit or a restored backup, passes neither step. The
routine can then hold a capability with no conduct doc behind it. Nothing is broken when that
happens, so it is reported rather than corrected: the setup surface shows a `cover_or_drop` row.

### `effect:`: what a toggle means

Every rule and permission carries an `effect:` in its frontmatter with three lines: `with` (what the
routine does when it holds the doc), `without` (what it does otherwise) and `when` (when to hold it).
The console shows them beside the checkbox, because a title names a topic and does not say what
ticking the box changes. For a rule, `when` is also the line the state digest shows a run beside the
slug (`rules.when_lines`). The linter asks for the lines; whether they describe a behaviour is the
author's job.

### `expects:`: the soft edge

`requires:` may name only actions and utils, and it is enforced. `expects:` names other entities the
instructions presume, such as a machine or a readable folder. It grants nothing and never fails a
save; an unmet one is an `interrupts` row on the setup surface.

```yaml
expects:
  fs-read: ["~/some/folder"]   # entity class -> names; "*" means at least one of the class
```

- **It is legal on a rule**, where `requires:` is a lint error: a rule may say what it presumes but
  never switches a capability on.
- **Declare it only when a holder without the entity can do nothing the doc describes.** The row
  appears on every holder, so a conditional presumption is noise on most of them.
- **Leave out what a util already declares.** A util's secrets and private stores come from its own
  header, and a second copy would drift.

A filesystem name is compared in its canonical spelling, with `~` expanded
(`declarations.normalize_expects`). No doc in the shipped library declares `expects:`.

## Rules

A rule lives at `<libraries_home>/rules/<slug>.md`: a heading `# rule: <name> — <summary>`,
frontmatter with at least three `tags:` and an `effect:`, optionally `expects:` and `assists:`, and
no `requires:`. The shipped set is 29 rules, one file each in `library-seed/rules/`;
[curated rules](curated-rules.md) records where each came from.

| rule | what it states |
|---|---|
| `evidence-discipline` | every claim is traced to an observation in this run; a blocked step is reported as a gap |
| `ask-policy` | do what you can reach, request what you lack, bring the user only their decisions |
| `fix-the-cause` | a correction or a failure names a cause to remove, in this run |
| `problem-routing` | a problem goes to its owner as a diagnosis; a hand-off is answered in the run that gets it |
| `decision-card` | make the decision cheap to make: one self-contained question above comparable options, a labelled recommendation, a stated default |
| `decision-record` | keep the reasoning the artefacts cannot carry, where the next run reads it first |
| `web-research` | look up facts and existing solutions before relying on memory or building from scratch |
| `outcome-first` | a routine is judged by what its principal gets |
| `verify-independently` | check an outward-facing deliverable from outside the reasoning that made it |
| `audit-coverage` | report everything found and everything not examined |
| `change-scope` | change exactly what the task needs, then finish the change |
| `make-failure-visible` | code and tests you write must fail loudly |
| `work-order` | prove the uncertain part first, commit to it, then harden |
| `write-as-the-principal` | text that goes out as the user's reads as theirs |
| `correspondence` | a message you sent is an open thread until it is answered |
| `feedback-loop` | act on what readers say in the run that reads it; notice when nobody responds |
| `interface-craft` | design for this brief and reader, then look at what you built |
| `git-checkpoint` | an undo point before you edit a project repo |
| `second-opinion` | one independent read before a judgment that cannot be taken back |
| `before-you-send` | establish that a message should go out at all, and that it has not already |
| `open-threads` | keep a thread open until it is answered, a question to the user included |
| `outgoing-draft` | the user edits the full text before it goes out; a hold stands until they say send |
| `unconfirmed-send` | for a routine the user gives it to, not cancelling an announced draft is the sign-off |
| `text-for-its-reader` | a text carries only what its reader can use, and nothing that is not true |
| `scam-tarpit` | keep a recognized scam occupied without exposing the user |
| `scope-of-a-go` | an approval covers the act the user weighed, and nothing else |
| `conclusion-scepticism` | attack your own conclusion before anything rests on it |
| `resource-economy` | spend the cheapest thing that can answer the question; make long steps resumable |
| `watch-it-move` | judge a moving deliverable over time, not from one frame |

The first seven are `DEFAULT_RULES` (`config/base.py`), the conduct every kind of work meets. A
conversation starts with those except `decision-record`, because its plan file is its spine, plus
`git-checkpoint`. The others belong to a kind of work. Most arrive with the settings pattern for that
kind ([patterns](patterns.md)); the last ten are in no shipped pattern, so you add them yourself.

### Which rules bind a routine (the set)

`rules:` holds slugs, never copies. The state digest names each held rule with the moment it
applies, and the run reads the prose with `read_rule` when it needs it, which keeps every turn lean.

You change the set in one of two places:

- **A routine:** the *General rules* panel on its page, as part of the page's one accept. While a run
  is active the accept is held and applied when that run ends.
- **A conversation:** its rule picker, through `POST /api/conversations/{slug}/rules`
  (`web/routines/authority.apply_rule_edit`). This one reaches a live reply. An added rule arrives
  as an engine note carrying its prose at the next turn boundary. A removed one arrives as a note
  that it no longer binds; the opt-in `erase` also withdraws the text, which costs the provider's
  prompt cache from the first rewritten message on.
- **The rule itself**, on the Library tab: its page carries the fleet as a picker, and binding it to
  as many routines as you like is ONE act — `POST /api/library/rules/{slug}/bind`, previewed by
  `…/bind/preview` and confirmed with that preview's digest (`web/library/bind.py`). It is the
  per-routine write in a loop: each routine gets the same config commit and the same signal to a
  live run. It is deliberately ADDITIVE — it binds and never unbinds — because a rules list written
  wholesale unbinds by forgetting, and that hazard has no place in a door that touches the whole
  fleet at once. Unbinding stays on the routine's own page, where one routine is in front of you.

A run changes the set only through a `config_patch` naming `rules`: a card you decide, or none at all
where you set [`config_confirm: never`](#the-settings). It may read any rule in the library, because library prose has no side
effect; reading one it does not hold applies it for that run only. `read_rule` with `name: "list"`
returns the catalog and marks the rules that bind.

### Who may change the text

There is one copy, so a revision reaches every holder at its next run.

- **You**, on the Library tab.
- **A routine holding `rule-authoring`**, with `write_rule`: `content` for a new rule, `anchor` and
  `replacement` to revise one in place. The linter runs before the approval question, and the
  question names what the change does to the routines holding the rule.

`write_rule` has its own approval dial, `rule_confirm`, apart from the `confirm` of `write_util`,
because rewording a rule affects everyone holding it. A new rule binds nobody until you bind it.
A rule that has the engine perform an action is put to you whatever the dial says, and the question
names each action ([rule assists](rule-assists.md#an-action-the-engine-performs)).

There is deliberately no action that removes a rule: deleting one would unbind every holder with
nothing to catch it. A run that believes a rule should go says so in a report, and you delete it.

A candidate text can be measured before it is approved. `rsched rule-replay <slug> <candidate-file>
--points FILE` re-decides past turns with the candidate in force (`engine/loop/rulereplay.py`,
`cli/rule_replay.py`) and reports two arms apart: turns where the targeted failure happened, whose
action should change, and good decisions, whose action should not get worse. `--dry-run` says which
points the archive can decide and spends nothing; `--baseline` also decides each point with the
current text, so a difference can be attributed to the revision.

### `assists:`: surfacing a rule at its moment

A rule may declare assists: a moment, a predicate named from the engine's registry, and the line to
show when it holds. The body keeps the reasoning, and the engine does the noticing. An assist grants
nothing. The moments, the predicates and how a new assist reaches a live library are in
[rule assists](rule-assists.md).

## Capabilities

```yaml
capabilities:
  actions: [write_util, revise_util]  # gated action kinds switched on
  utils: [signal:send]                # reserved utils, whole or one verb, by name
  confirm: creations                  # write_util approval: always | creations | never
  rule_confirm: always                # write_rule approval: always | creations | never
  remind_confirm: always              # curated-reminder approval: always | creations | never
  config_confirm: always              # its own config patches: always | own_fields | never
  runs: last                          # previous runs it may read: last | all
  reminders: local                    # reminder layer: none | local | global
  jobs: off                           # job layer: off | on
```

The gated kinds (`capabilities.GATED_KINDS`) are `write_util`, `revise_util`, `remove_util`,
`write_rule`, `write_recipe`, `schedule_run`, `shell` and `detach`. Two are tokens rather than
actions a run emits: `revise_util` is `write_util` on a util that exists, and `write_recipe` is a
write into the routine's own recipe. `detach` is structural: a root conversation has it, no config
names it, and a request for it is refused. The `util` action, `read_rule`, memory and the routine's
own scripts are not gated.

A new routine starts with its settings pattern's mapping. Without a pattern it starts with
`DEFAULT_CAPABILITIES`: `write_util` and `revise_util` with `confirm: creations`, no reserved util,
`runs: last` and `reminders: local`.

### The settings

- **`confirm`** is who approves a util change. A revision that widens what the util reaches is asked
  about at every level, because it is a new grant for every routine calling the util.
- **`runs`** is enforced in the read actions and in the sandbox alike, so a util handed a deeper path
  is refused too ([sandboxing](sandboxing.md)). A run always reads its own run directory. `none`
  exists for child runs; a routine's floor is `last`.
- **`reminders`**: `local` lets a run write and apply its own reminders; `global` also lets it write
  the curated store, under `remind_confirm` ([reminders](reminders.md)).
- **`jobs`**: `on` makes the routine keep its standing work as jobs ([jobs](jobs.md)).
- **`config_confirm`** decides which of its own config changes need no click
  (`permissions/configdial.py`, below).

A run proposes a config change with an `ask_user` carrying a `config_patch`; the dial says whether
that patch becomes a decision card:

| level | applied without a card |
|---|---|
| `always` | nothing |
| `own_fields` | a patch naming only `budgets`, `efforts`, `deliberation`, `keep_runs`, `ladder_turn_interval`, `oversight_turns` |
| `never` | a patch naming any field that is not sealed, `schedule`, `enabled`, `run_gate`, `rules` and `outcome` included |

The sealed fields always need your decision: `permissions`, `capabilities`, `fs_read_roots`,
`fs_write_roots`, `models`, `grants`, `connections`, `machines`, `root_check` and `isolation`.
No level lets a routine widen its own authority, lift the rating of a root login's calls or move its
commands to another place. The dial
is enforced where the patch is applied, not in the run that asks. A patch is applied whole or not at
all, and one that names another routine is always a card.

### Names and verbs gate a util

`utils:` names a whole util (`browser-session`) or one verb of it (`signal:send`, the util's first
argument). Reserving a verb is how a routine reads a channel freely while sending stays a decision:
the other verbs of `signal` remain open. Which utils are reserved is defined by the library, as the
union of every permission's `requires.utils`. A util no doc names is open to every routine.

### The gate follows `calls:` too

A util's `calls:` line gives the caller its callee's secrets, network and filesystem needs in one
sandbox. Naming a sibling could therefore open a reserved util by a side door. The gate
(`permissions/utilgate.py`) walks that tree and refuses a call when both of these hold:

- the tree reaches a reserved util of which the routine holds no verb; and
- the edge confers something: the callee declares secrets, or the caller's source runs it with `gu`.

A caller that merely declares a callee it neither runs nor takes a credential from is not refused.
The refusal names the edge and routes to the request for the reserved util.

## Permissions (conduct docs)

A permission lives at `<libraries_home>/permissions/<slug>.md`. The library copy is the only
authority for `requires:`; a routine holds the slug.

```yaml
---
tags: [tool-use, utils, authoring]
effect:
  with: …
  without: …
  when: …
requires:                      # the key is mandatory; `{}` when it presumes nothing
  actions: [write_util]
  utils: [signal:send]
---
# permission: <name> — <summary>
<a short body, shown in the console and in the prompt's CAPABILITIES section while held>
```

A setting in `requires:` is a lint error: an approval level or a history depth is your choice per
routine, never a doc's demand.

The shipped set is 17 docs, one file each in `library-seed/permissions/`. A doc exists where holding
it is a decision: a channel that reaches a person, an act that changes what every routine shares, or
a reach outside the routine's own world.

| permission | requires | what it lets a routine do |
|---|---|---|
| `util-authoring` | `write_util`, `revise_util` | create and revise shared utils |
| `util-removal` | `remove_util` | delete a shared util |
| `rule-authoring` | `write_rule` | write and revise the general rules |
| `recipe-authoring` | `write_recipe` | revise its own `main.md`, `stages/` and `tuning.yaml`, and propose a revision of another routine's recipe |
| `scheduling` | `schedule_run` | arm or cancel a one-shot future run |
| `shell` | `shell` | run a host command in the run's own sandbox |
| `outbound-mail` | `mail:send` | send email from the user's mailboxes |
| `browser-sessions` | `browser-session` | drive the shared signed-in browser ([browser sessions](browser-sessions.md)) |
| `desktop-sessions` | `desktop` | work at a screen of its own ([the machine](machine.md)) |
| `darknet` | `darknet` | read Tor hidden services ([darknet](darknet.md)) |
| `usenet` | `usenet:post` | post articles ([usenet](usenet.md)) |
| `notifications` | `ntfy` | push a notice to the user's own devices |
| `messaging-discord` | `discord:send` | post through the bot |
| `messaging-signal` | `signal:send` | send Signal messages as the user |
| `messaging-telegram` | `telegram:send` | send Telegram messages as the user |
| `messaging-whatsapp` | `whatsapp:send` | send WhatsApp messages as the user |
| `messaging-zulip` | `zulip:send` | post to Zulip as the user |

`util-authoring` is the default (`DEFAULT_PERMISSIONS`) for a routine and a conversation; the others
arrive with a settings pattern or a click. There is one messaging doc per channel because each names
a different audience and a different credential.

A proposal to revise another routine's recipe is always one decision card, and the edit is made by a
run of the routine that owns the recipe ([revise recipe](revise-recipe.md)).

### What enforcement looks like

A run's action kinds are the workflow's `tools:`, narrowed to the ungated kinds and the gated ones
switched on; `finish` and `report` are always there. A call that needs something the run does not
hold is rejected inside the schema-retry cycle, before it becomes a turn. The error names the way
out: the access request to file, or that you already declined it. These are checked that way:

- a gated kind that is switched off, or a reserved util;
- a read into `runs/` beyond the `runs` depth;
- a write into the routine's own recipe without `write_recipe`;
- a `write_util` for a slug you deleted from the library, which needs `recreate:<slug>`.

The model sees what it holds in the prompt's CAPABILITIES section: the capabilities, the held
permissions, and each one's short body.

A child run has permissions and capabilities off: no gated kind, no reserved util, no recipe write,
no rules of its own. Budgets, filesystem roots and the schedule are plain config, not capabilities.
The sandbox is a separate layer that every util, script and shell command runs in. So is
[where those commands run](machine.md), on the host or in the instance's virtual machine.

A run of a conversation that you put in admin mode has its capability checks lifted, and only those;
[admin](admin.md) says how.

## Access requests: the grant model

A run that meets a gate files an `ask_user` with `request: "<entity id>"` and says in the question why
it needs it. The Decisions page shows the decision buttons. The vocabulary is
`permissions/entities.py`:

| entity | what a grant opens | allow once | what allow forever writes to `routine.yaml` |
|---|---|---|---|
| `action:<kind>` | a gated action kind | yes | the capability, with a permission doc that covers it |
| `util:<name>`, `util:<name>:<verb>` | a reserved util, or one verb | yes | the capability, with a permission doc that covers it |
| `runs:last`, `runs:all` | the read depth of previous runs | yes | the setting, raised only |
| `secret:<NAME>` | a secret of the shared store, in util and script calls that declare it | yes | a `grants:` row set to true |
| `fs-read:<path>`, `fs-write:<path>` | a filesystem root | yes | the root, added to `fs_read_roots` or `fs_write_roots` |
| `connection:<provider>` | the provider's connected account | no | the account, in `connections:` |
| `machine:<name>` | a configured machine | no | the name, in `machines:` |
| `reminders:local`, `reminders:global` | the reminder layer | no | the setting, raised only |
| `recreate:<slug>` | writing a util you deleted | no | nothing: refused, because a fresh deletion must outrank an old grant |

### The decisions

- **Allow forever** makes the change in the last column. For an action or a util it activates one
  covering permission doc, the first by slug, and enables only the named util at the grain that doc
  reserves. Other utils the doc names stay off. **An action is wider:** it enables every action the
  held docs require, so allowing `action:revise_util` through `util-authoring` also enables
  `write_util`. If no doc covers a util, the click is refused.
- A request to write in a folder says on its card which routines write there from the other side of the
  virtual machine's boundary, where no file lock reaches (docs/machine.md). It refuses nothing.
- **Allow now** holds for the whole of this run, resumes included. A conversation is one run, so it
  keeps the grant across its replies. The next run asks again.
- **Allow once** is spent by the first matching action that is dispatched. An action that was
  refused, declined or never reached its target does not spend it. A secret is spent by the next util
  or script call whose `calls:` tree declares it. A filesystem root is spent by the next file action
  under it, `runs:` by the next read of another run, and `action:write_recipe` by the next file action
  that changes the recipe. All three are also spent by the next util, script or shell command, because
  the sandbox opens them to every command and the engine cannot see inside one. `action:revise_util` is
  spent by revising a util and `action:write_util` by creating one. A write that changed nothing, such
  as a util that failed its selftest or a rule that failed the lint, spends nothing. A script riding a write (`then_script`) counts as a script
  call. The observation that spent it says so with an `[ONCE-GRANT SPENT: …]` line. An unspent grant
  lasts as long as the run, resumes included.
- **Deny now** holds for this run.
- **Deny forever** writes a `grants:` row set to false. The run is told the user has permanently
  declined it and is not to ask again.

### Who writes a decision

A forever decision is written by the web layer at your click (`permissions/grants_apply.py`), and the
write is recorded in the config change log. The engine never writes `routine.yaml`. A now or once
decision is written by nobody to the config: it lives in the run's own overlay
(`engine/asks/grantoverlay.py`, `grants-now.json` in the run directory).

Either way a live run can use the grant from its next turn boundary, where the policy is rebuilt and
the action schema projected again. A decision made between runs is applied at boot, before the
prompt is composed.

A child run cannot request. It inherits its parent's resource grants (filesystem, secret, connection,
machine) and none of its capability grants.

A request is checked before it is filed (`permissions/availability.py`), and corrected instead when
no answer could help: the entity is already held or already declined, the secret is not in the shared
store, the machine is not configured, the provider does not have exactly one connected account, or
the path is a credential store or lies inside the run's own directory.

Only one of the typed decisions settles a request. Free text is held as a message while the run
waits. **Ask back** ends the wait undecided and gives the run your words to answer; nothing is
granted, and the record stays open until the run submits the request again.

### Taking a decision back

Removing a `grants:` row returns the entity to undecided. On the routine page that is the *Declined
access* panel and the *Secret exposure* dial. In a conversation, the capabilities panel clears one
named row at a time (`web/conversations/grants.py`), and its secret exposure dial can also decide a
name in advance (`PUT /api/conversations/{slug}/secret-exposure`). These routes are operator-only: no
bearer token a run holds may change anything (`auth.ROUTINE_TOKEN_MUTATIONS` is empty), or a run
could clear its own denial.

To revoke a capability, a binding or a root, change it on the routine page. Declining a request for
something never revokes what is already held, so a declined `util:signal` leaves a separately granted
`signal:read` working.

### Secrets

A util receives only the secrets its header declares, and each name of the shared store is decided
per routine. A secret the routine owns itself (`secrets.d/<slug>.env`) needs no decision, and it
shadows a shared one of the same name.

- **Undecided and required:** the first util or script call that declares it files one blocking
  request naming every such secret. If nobody answers in time, the call does not run.
- **Undecided and optional** (`NAME?` in the header): withheld without asking. The run requests it
  when a call really needs it.
- **Declined:** withheld, and the call still runs. Declining a secret withholds that credential and
  does not disable the util; to forbid a util, withhold its `util:` grant.

The engine's own credentialed call goes the other way: the vision fallback of `view_image` is refused
on a declined secret. The engine refuses for calls IT chose to make and withholds for calls the run
chose (D213), so a decline never silently degrades work the run did not ask for.

A request for a reserved util also asks for the secrets it needs, so that one decision makes it
usable (`engine/asks/exposure.widen`). Only required, undecided names in the shared store are added,
only those the requested verb uses, and the question names each one.

### What is never grantable

Some things are refused by structure and have no entity. The seals are one table
(`sandbox/sealtable.py`), read by the action checks, by the gate on a file action's resolved path
(`engine/files/seals.py`) and by the sandbox.

- **`routine.yaml`:** refused in every file action and withheld from the sandbox. Where the sandbox
  does not engage, a change is detected and named rather than prevented ([sandboxing](sandboxing.md)).
- **`runs/`:** written by the engine alone.
- **`.memory/`:** reached only through the memory actions, because the engine owns its index.
- **Which rules bind a routine:** config. The grantable thing near it is `action:write_rule`.
- **Permission docs:** they arrive with a capability and grant nothing.
- **The credential stores** (`permissions/fsroots.py`): in the instance config directory,
  `secrets.env`, `secrets.d/`, `connections.json`, `vapid-private.pem` and `.mounts/`; and
  `~/.credentials` and `~/.ssh`.

A path is guarded when it is a credential store, lies inside one or contains one, as written or once
its links are followed. The config directory is therefore refused, while `config.yaml` alone can be
granted. The guard applies to a run's request, to every edit and creation in the console, and to
settings patterns. A file that already lists such a root keeps it and is reported by the loader,
because dropping it would fail the next run with nothing naming the cause. Narrowing that root is
accepted.

The refusal is worded per path, because the two cases call for different moves. A path that IS a store,
or lies inside one, is told which stores are never grantable and to grant the specific file it needs. A
path that merely CONTAINS one — every home directory — is told which store is inside it and to grant a
directory holding none; a subdirectory is usually the one meant. The console's directory picker asks the
same guard: a folder containing a store is browsable, since descending past it is the way out, but it
cannot be selected and the row says why.

## The setup surface

The setup surface answers what a routine still needs. `setup/surface.py` joins the routine's config
with the library's `requires:` and `expects:` and with the headers of every reserved util it holds,
walked over `calls:`. It also reads the routine's own files and runs. Each unmet row says what the
gap costs:

| severity | meaning | in the console |
|---|---|---|
| `blocks` | the call is rejected or fails | fails |
| `interrupts` | the run stops to ask you | interrupts |
| `note` | worth knowing; nothing is broken | note |

Nothing is stored. The library moves under every holder, so the surface is computed at each read:

| where | what it does with the rows |
|---|---|
| the routine page (`GET /api/routines/{slug}/surface`) | shows them, each with the way to its control |
| `rsched validate` | prints `FAIL`, `WARN` or `NOTE` per unmet row; a `blocks` row fails the command |
| run boot | an engine note with the `blocks` and `interrupts` rows the run would otherwise discover mid-way |

The boot note is advisory. A library too broken to read yields no note, because a diagnostic must
not stop a run. A `note` row stays out of it, since only the operator can act on one.

The rows come from three emitters: `setup/needs.py` (util secrets, private stores, `expects:`),
`setup/capabilities.py` (capabilities a held doc lacks, or that no doc covers) and
`setup/routine.py` (schedule, phase, outcome, overhead and gate). The vocabulary they share,
including the rule that one entity keeps one row, is `setup/nodes.py`.

### The outcome row

`recipe:outcome` asks whether the routine says and measures what it produces for its principal. Three
things are asked in order, and the first one missing is a `blocks` row with the remedy
`declare_outcome`:

1. an `outcome:` contract in `routine.yaml`;
2. a `scripts/outcome.py` that computes it, which the engine runs after every run;
3. a `## Done when` line naming one of its measures by id. A recipe with only process lines can be
   met in full by a run that produced nothing.

A conversation, a switched-off or retired routine and a directory with no `main.md` owe none.

### The other rows about the routine itself

- **Schedule** (`note`): its lane suppresses its own cron, nothing ever starts it, or it has
  reached its finish line.
- **Phase** (`note`): `state/phase.json` records the phase under another key.
- **Overhead** (`recipe:overhead`, `note`): its recent runs spent most of their actions on the
  routine's own records ([run analytics](run-analytics.md)). The remedy is to revise the recipe,
  where that bookkeeping is built in.
- **Gate** (`gate:<check id>` and `gate-unknown:<check id>`, `note`): a gate check that has never let
  a fire be skipped, or never could be answered ([run gates](run-gates.md)).

### The remedy

An unmet row carries a `fix`: a kind and its parameters, such as
`{"kind": "add_secret", "name": "FOO_TOKEN"}`. It says what has to happen, never where, because each
reader puts it differently. The routine page maps the kind to a control and scrolls to it. `rsched
validate` and the boot note end the line with the sentence `REMEDIES` holds for it
(`setup/remedies.py`), kept terse because at boot it is prompt text.

A row that reports a deliberate state carries no `fix`, because the only one would be to undo it:
`action:write_recipe` switched on, `schedule:goal` once the finish line is reached, and a `secret:<NAME>` you
declined. Where two checks reach one entity, the worse severity wins, and then the row without a
`fix`.

### Adding a `fix` kind

A kind is emitted once, in a `node` call, and registered in four places:

1. **Its words:** `REMEDIES` in `setup/remedies.py`. `test_every_kind_of_remedy_has_its_words_and_its_panel`
   holds the table and the next one equal to the emitted kinds.
2. **Its panel:** the `FIX` map in `static/views/routine/remedies.js`.
   `test_no_fix_kind_reaches_the_console_without_a_case_here` holds its keys equal to `REMEDIES`.
3. **Its anchor:** the section id of the panel that owns the control, or the attribute stamped on the
   control itself (`data-ability`, `data-drop`). Nothing static can see a wrong one.
4. **Its journey:** a row in `CASES` in `tests/ui/routine/test_surface_fix.py`, which presses the
   offer in a browser and checks that it lands on that control. This is what proves the anchor.

### The reverse reading: who depends on this?

A library change can break a routine nobody touched. `setup/library_impact.py` computes each holder's
surface against the current library and against the proposed one, and reports who gains a `blocks` or
`interrupts` row. A holder that declined a secret the change newly needs is listed too, worded as
declined rather than broken.

| who writes the library | what they are told |
|---|---|
| a run, with `write_util` or `write_rule` | the approval question names the holders and what the change breaks |
| you, on the Library tab | `POST /api/library/{kind}/{slug}/impact` previews it; a breaking save must carry the preview's `impact_digest`, or it is refused with 409 |
| a sync, a hand edit, a restored bundle | nothing asks beforehand, so `daemon/watches/library.py` watches the library's git HEAD |

The watcher files a `library-drift` card for each gap that blocks a routine, naming the commit that
opened it where one can be named. A card is withdrawn when its gap closes, which is checked when the
library moves and every ten minutes. Dismissing a card is the answer to it: the gap is not raised
again while it stays the same (`library/drift.py`). If its state or its reason changes, it is asked
again and the card says what changed. Once a gap closes, its answer is forgotten.

## Working with them

- **See what a routine may do:** the *Permissions & capabilities* panel on its page. Each held
  permission is a card with everything it depends on and a verdict: `ready`, `needs a decision` or
  `will fail`. A last card lists the capabilities no held doc requires.
- **Change it:** tick or untick a permission there. The change takes effect at the next run.
- **Write a permission:** Library tab, Permissions. To reserve a util, name it in the doc's
  `requires.utils`; from then on every routine needs the capability to call it.
- **Change what a rule says:** Library tab, Rules.
