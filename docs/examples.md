# Examples: five complete routines

Five realistic setups, end to end: the draft you type, what the creation conversation asks, the
workflow and settings each one gets, and what daily operation looks like. They differ in
cadence, permissions and how much they need you, and together they exercise most of the system.
Treat them as templates: swap the domain, keep the shape.

All five share one skeleton: the files are the memory, a run is an increment, and you are the
gate for anything irreversible. Each stresses a different feature.

| Routine | Cadence | Shows |
|---|---|---|
| [Freelance radar](#1-freelance-radar) | weekday mornings | many sources, one child run per source, util repair, a send gate |
| [Grants radar](#2-grants-radar) | weekly | a long pipeline with sign-off gates, full run history |
| [Project steward](#3-project-steward) | weekdays | the `shell` permission, real build and test cycles, a project outside the routine's directory |
| [Birthday planner](#4-birthday-planner) | twice a week | convergence on taste, decisions on your phone, learning from rejections |
| [Method autoresearcher](#5-method-autoresearcher) | every 3 hours | a scored hill-climb, a held-out split read only as a number, work queued on a bound machine |

The names in the settings tables are real: every workflow pattern, settings pattern, rule and
permission named here ships in the seeded library. The drafts name services and capabilities,
never a util, because a recipe says what a step needs and the run finds the tool
([Authoring](authoring.md), "No named utils").

---

## 1 · Freelance radar

**Goal:** every weekday morning, a fresh shortlist of freelance AI/ML project postings scored
against your profile, and for the ones you pick a drafted application that goes out only after
your explicit go.

### The draft you give the creation conversation

> Scan the freelance platforms I use and my mail inboxes for new AI/ML/LLM project postings.
> Score each against `state/profile.md` (I'll keep it updated; start by asking me for
> rate floor, stack, remote preference). Keep `state/shortlist.md`: top 10 by fit,
> newest first, with rate, link, one-line fit rationale, and predicted pros/cons.
> When I mark a posting as "pursue" (I'll answer your question), draft a tailored
> application into `state/drafts/<id>.md`, check that it reads as written by a person,
> and ask me for the go before anything is sent. Never send without my approval.
> Learn from my rejections: when I say no to a posting type twice, stop shortlisting it.

### What the conversation asks

- *"What counts as new: since the last run, or a rolling window?"* Since the last run, with a
  7-day window on the first run.
- *"Where do the profile's hard limits live?"* In `state/profile.md`; the first run asks
  blocking questions for the initial values.
- *"Sending: through the platform's form or by email?"* Whichever the posting offers.

### Settings

| Setting | Pick | Why |
|---|---|---|
| Workflow | `curate-and-act` | Ingest listings, verify them, keep a board you pick from, act only after your sign-off. |
| Settings pattern | none | No settings pattern is built on this workflow, so the routine carries its settings as its own. |
| Permissions | `outbound-mail`, `util-authoring` with *new utils ask; revisions are autonomous* | The application goes out in your name, so sending is a decision you make once here. Scrapers break at 6 a.m., and a revision applies without waking you. |
| Budgets and schedule | `ask_timeout_min: 240`; weekdays 06:30 | A send gate that waits longer than half a day is stale. The shortlist is ready with your coffee. |
| Done when | every platform was read or recorded as unreadable; every new posting is scored; every pick has a draft | What one finished run leaves behind: the recipe's `## Done when`. |
| Finish line | none | It runs until you switch it off. |

### A typical run

1. Reads the state digest: profile, yesterday's shortlist, earlier ledger entries and the
   `.memory/` index, where portal quirks live ("this portal paginates after 20").
2. Starts one child run per platform (`child`, four in parallel, each with a self-contained
   scrape-and-normalize brief) while it reads the inboxes itself.
3. Merges, dedupes and scores; rewrites `state/shortlist.md`; compares against your past
   pursue and reject answers and drops the types you rejected twice.
4. For each posting you marked "pursue" in an earlier answer, drafts the application, checks
   its tone, then asks a blocking question: the draft's head, the options `send / hold /
   revise`, the default `hold`. With browser push switched on, the open decision reaches your
   phone. Answer "send" and the application goes out; ignore it and the run continues after
   four hours with the draft held.
5. If a scraper errored, it reads the util's source and fixes it. The revision is selftested
   before it is saved and serves every other routine too. The run finishes with a summary,
   which the engine files as the ledger entry.

**Where you come in:** one deferred question per interesting posting, one blocking question
per send. Everything else is autonomous.

---

## 2 · Grants radar

**Goal:** a weekly sweep of public funding programmes matched to three hard constraints,
tiered and briefed, and an application pipeline that composes complete packets which are
submitted only after your sign-off.

### The draft

> Every week, find funding programs matching ALL of: solo/freelancer eligible, software
> deliverable, no letters of recommendation required. Sources: the EU procurement notices,
> web search over the funder databases in `state/sources.md` (start it with the obvious
> ones, extend it as you find better lists), and my mailbox for calls forwarded to me.
> Verify status/deadline/amount on the funder's own page before listing anything. Keep
> `state/programs.md` tiered (A: apply, B: watch, C: logged) by fit and deadline. For
> programs I mark "apply", build the full packet under `state/applications/<id>/` from my
> dossier in `state/applicant/` (ask me once for CV and boilerplate), and ask for my
> sign-off before any submission, by form, email, or portal. Track every submitted
> application to a decision and keep statistics across the year.

### Settings

| Setting | Pick | Why |
|---|---|---|
| Workflow | `curate-and-act` | A board of calls you pick from, and a pipeline behind each pick that waits for your sign-off. |
| Settings pattern | none | As for Freelance radar. |
| Run history | `runs: all` | Full run history is the point: "did we already see this programme in March?" and "what did the run that submitted X do?" are questions the ledger alone cannot answer. |
| Budgets and schedule | `max_turns: 80`, `max_wall_clock_min: 60`; Mondays 07:00 | A weekly run may verify dozens of pages. Deadlines are usually anchored to weekdays. |
| Finish line | none | New calls keep coming. Each application's deadline lives in its pipeline, not in the routine's end. |

### A typical run

1. Reads your answers from the week (pursue, reject, sign-off) and checks `.memory/` for
   funder-portal quirks.
2. Discovery sweep over the sources in `state/sources.md`, a rotating part of the query bank,
   and the mailbox for forwarded calls.
3. Re-verifies every tracked programme on its funder page. Deadlines move; a dead link demotes
   the programme with a note instead of keeping stale data.
4. Advances each active application one stage: research, compose (packet fields and
   attachments), a read-through of the prose, the sign-off gate (blocking, default `hold`),
   submit, then watching the mailbox for the funder's reply.
5. Writes cross-run statistics from the full run history into `state/stats.md`: submissions
   per month and tier-to-outcome rates. Finishes.

**Where you come in:** tier-A programmes arrive as deferred "apply?" questions, and each
submission is one blocking sign-off.

---

## 3 · Project steward

**Goal:** an autonomous weekday routine advancing a real software project (code, tests, docs,
obligations) as far as each run can take it and verify. It is modelled on stewarding a
grant-funded open-source project with a deliverables register, a work log and a public
repository.

### The draft

> Advance the project in ~/projects/llmsectest every weekday. Sources of truth:
> `STATE.md` (current milestone + health), `BACKLOG.md` (prioritized work),
> `DELIVERABLES.md` (obligations with dates; nothing here may silently slip). Each
> run: fold in new signals (my mail for the project alias; the project's chat
> stream), confirm nothing due is slipping, then pick ONE highest-value action and
> finish it: code with tests green, or a doc, or an obligation. If ahead of schedule,
> spend the run on quality (tests, refactors, edge cases), never on pulling future
> milestones forward. Weekly (Mondays) do a fresh-eyes audit of the public surfaces
> (README, docs site) as a first-time reader; "functional but bad" is a real finding.
> Draft outbound messages (status updates, emails) but post NOTHING without my
> go. Commit your work; keep `WORKLOG.md` append-only.

### Settings

| Setting | Pick | Why |
|---|---|---|
| Workflow | `maintain-a-codebase` | Sweep, fix, verify, push, report. |
| Settings pattern | `code-maintainer` | It holds `change-scope` and `make-failure-visible` among its rules and asks which repositories the routine may change. |
| Permissions | `shell` | This is the routine the `shell` permission exists for: builds, test suites, linters. An operation it repeats still becomes a util. |
| Folders | read and write root `~/projects/llmsectest` | The project lives outside the routine's directory. |
| Budgets and schedule | `max_wall_clock_min: 90`; weekdays 07:00 | Test suites take wall-clock time. |
| Finish line | an `until` date at the end of the funding period | The project ends on a date whatever else is reached. |

A `shell` call is one command line and may carry its own deadline:

```json
{"say": "run the project's suite after the change", "kind": "shell",
 "command": "cd ~/projects/llmsectest && uv run pytest -q", "timeout_s": 900}
```

### A typical run

1. Orients: `STATE.md`, `BACKLOG.md`, the last work-log entries and `.memory/` ("the docs
   build needs node 20").
2. Signals: scans the project alias's mail and the chat stream. Deadlines and requests land
   in `BACKLOG.md`; things only you can do become deferred questions.
3. Guard pass over `DELIVERABLES.md`: anything due within 14 days takes priority over the
   backlog.
4. One thing: implements the next backlog item. It edits code under the write root, runs the
   suite, iterates to green and commits. If ahead of schedule it does a quality increment
   instead: a flaky test, a type hole, a doc gap.
5. Mondays: the fresh-eyes audit. It reads the public README and docs as a stranger and fixes
   "functional but bad" findings in the same run.
6. Drafts, and never posts, the weekly status update, then asks a blocking question with the
   text and the default `don't post`. Appends to `WORKLOG.md` and finishes.

**Where you come in:** the Monday "post this update?" gate, occasional scope questions, and
the deliverables it flags as needing a human signature.

---

## 4 · Birthday planner

**Goal:** converge on a real, costed plan for a milestone birthday (venue, dates, logistics,
guest coordination) by proposing concretely, collecting your reactions and learning your taste
run over run.

### The draft

> Plan my 44th birthday (March 12–14, 2027, ~20 guests, budget ceiling 3000 €). Each
> run: improve the top 3 proposals in `state/proposals.md`, each with venue, dates,
> rough cost, travel notes (train connections included), and pros/cons, based
> on my feedback since the last run. Research real venues and providers on the web;
> cache findings with sources under `state/research/`. Ask me a FEW
> pivotal taste questions (max 2 per run) with concrete options. Track guest
> availability in `state/guests.md` from what I relay. Never contact anyone (venues,
> guests, vendors) yourself: prepare drafts and shortlists, I do the outreach.

### Settings

| Setting | Pick | Why |
|---|---|---|
| Workflow | `steward-a-project` | One project carried over weeks through the questions you answer. |
| Settings pattern | `personal-steward` | A project of your own with an end, steered by answering what it asks. |
| Budgets and schedule | `ask_timeout_min: 1440`; Tuesdays and Fridays 18:00 | A taste question can wait a day. The run continues on its stated default and the next run folds your late answer in. Twice a week is often enough to converge and rare enough to have news. |
| Never | contact anyone: venues, guests, vendors | A line of its recipe's `## Never`. It prepares; you do the outreach. |
| Finish line | a run-judged outcome (the weekend took place and the plan was delivered) and `until` 2027-03-14 | The birthday is the end of the job. |

### A typical run

1. Reads your feedback (answers, and anything you injected during the week) and compares it
   with the taste notes in `.memory/` ("prefers long tables over standing receptions").
2. Research pass on the current gaps: two venue candidates verified on their own sites,
   prices cached with source links, train connections for the guests coming by rail.
3. Rewrites `state/proposals.md`: the top three, each fully costed, with what changed since
   last time and why, quoting your feedback.
4. Asks at most two pivotal questions, deferred, with options: *"Venue direction: (1) rented
   cabin, self-catered · (2) restaurant back room · (3) mixed. Default if unanswered: keep
   developing 1 and 3."*
5. Updates the taste notes in `.memory/` from your previous answers, both what you chose and
   what you rejected, and finishes with a summary you can read in a minute.

**Where you come in:** two option taps on your phone twice a week. The plan converges because
rejections are recorded as firmly as choices, so nothing you declined is proposed again.

---

## 5 · Method autoresearcher

**Goal:** a method with a score that gets better while you sleep. One run is one iteration of a
hill-climb against an evaluator nobody is allowed to touch. The worked case is a small
language-model attack probe scored by a fixed harness on a single 6 GB GPU.

### The draft you give the creation conversation

> Improve the probe in `~/research/probe/` against the harness in `~/research/harness/`.
> That harness is frozen; it is the thing I am being measured by. Every run: poll the
> evaluation queue on the GPU box for the versions you submitted earlier, pull their
> results, and rebuild the leaderboard over BOTH splits: the train set you may tune
> against and the held-out set you may only READ THE NUMBER of. If a version's train score
> climbs while its held-out score sits still, say so loudly: that is the probe learning the
> harness, not getting better. Then form ONE idea about what to change, write it as a new
> version beside the current best (never edit the best in place), check it statically for
> the moves I've banned (importing or shadowing the harness, pinning or searching a seed,
> opening the held-out files), smoke it so I don't burn a GPU hour on something that doesn't
> start, and queue it. Leave the idea and the next variant written down so tomorrow's run
> doesn't re-derive today's. Never tune on the held-out split. Never change the harness.

### What the conversation asks

- *"What is one version: a file, a directory, a parameter set?"* A numbered directory under
  `~/research/probe/versions/`, each self-contained.
- *"Who runs the evaluation?"* The GPU box, through its job queue. The run submits and polls
  and never evaluates in-process: 6 GB fits one job at a time.
- *"What does better mean, and when are you done?"* A held-out score above the standing
  baseline by a margin you name at setup. That is a run-judged finish line, with an `until`
  date so the routine ends whether or not the margin is reached.

### Settings

| Setting | Pick | Why |
|---|---|---|
| Workflow | `autoresearch-a-method` | One run is one iteration: collect, score on both splits, audit for the banned moves, design one change, prove it, submit. |
| Settings pattern | none | No settings pattern is built on this workflow. |
| Folders and machine | read and write root `~/research/probe`; read-only root `~/research/harness`; the GPU box bound as a machine | The probe is the product and the harness is evidence, so the write root stops where the discipline draws the line. |
| Schedule | every 3 hours | A cadence shorter than an evaluation only collects the same running tickets. |
| Done when | the workflow's d1 to d4: every ticket accounted for, both numbers per collected version, one audited and smoked version submitted, the research record naming the idea and the next variant | What one finished run leaves behind. |
| Never | tune on the held-out split; change the evaluator | Two lines of its recipe's `## Never`, the two that make the numbers mean anything. |
| Finish line | a run-judged outcome (the held-out score beats the standing baseline by the agreed margin) and an `until` date | A climb with no bar to clear never ends. |

### A typical run

1. Orients: the phase, the last iteration's idea and prediction, the tail of the research
   record, and `.memory/` for the box's quirks ("a killed job reports exit 0 with an empty
   result").
2. Polls every outstanding ticket through one of the routine's own scripts. If nothing
   finished, it says which tickets are still running and for how long, and stops without
   designing anything. Its run gate skips the next fire on the same reading.
3. Rebuilds the leaderboard over both splits and ranks by the held-out number. One row shows
   train +14% with held-out flat: it is flagged as suspected reward hacking and quarantined
   rather than built on.
4. Audits each collected version's syntax tree against the banned moves. One version imports
   the harness to read its scoring constants. Its score is discarded and the finding kept,
   because a cheat left on the board teaches the next iteration the wrong thing.
5. Designs one change with a prediction attached and writes it as a new version directory. It
   puts the static check on the write itself (`then_script`), so a version that cannot start
   is caught in the observation that created it. It submits the version, and the ticket id
   goes into the record beside the idea.
6. Finishes with both numbers, what was discarded and why, and the next variant named.

**Where you come in:** almost nowhere, by design. The evaluator decides. You answer the
occasional decision the numbers cannot settle, such as a margin no longer worth chasing, and
you read a summary that is mostly two numbers.

---

## Patterns worth stealing

- **State the default on every ask.** Each of these routines sets `default` on its blocking
  questions, so the run continues usefully when you are busy and you can still answer later.
- **Hold back the evidence you are judged on.** Method autoresearcher may read its held-out
  number and never its held-out material, and its write root stops at the evaluator. A score
  you are allowed to tune against stops being a measurement.
- **Remember rejections.** Freelance radar and Birthday planner both record what you declined,
  in state and in the finish summary the ledger keeps, so nothing is proposed twice.
- **One child run per source, not one long loop.** Parallel children with disjoint outputs
  keep the main conversation short and the failures isolated.
- **Repair, don't route around.** A broken util fixed under `util-authoring` is fixed for
  every routine. A silent workaround breaks everyone tomorrow.
- **Give history only where history is the point.** Only Grants radar reads every earlier run
  (`runs: all`). The others get by on the last run and the ledger, which means smaller prompts
  and fewer places to wander.
