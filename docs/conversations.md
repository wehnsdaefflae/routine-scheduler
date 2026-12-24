# Conversations

A **conversation** is an interactive, Claude-Code-like session with an agent: you type a task, it
works — running utils, reading and writing files, producing deliverables — and replies, and you
keep going turn by turn. It's the interactive counterpart to a scheduled **routine**: same engine,
same tools, same *the-workflow-is-the-harness* design, but driven by a present human instead of a
cron schedule.

Use a conversation when you want to *do a piece of work now, together* — explore a codebase, draft
and revise a document, clean a dataset, research something — rather than tend a recurring task.

## Conversation vs. routine

| | Conversation | Routine |
|---|---|---|
| Trigger | You, message by message | A cron schedule |
| Lifetime | One continuous session, resumed in place each reply | One run per fire, state carried in files |
| Instruction | Your first message (optionally seeded by a playbook) | A workflow, decomposed from your instruction at creation |
| Versioned? | **No** — the directory is not a git repo; delete means gone | Yes — the engine commits each run |
| Budget | None by default; any you set is per **reply**, fresh each message | Per **run** |
| Spine | A **working plan** the agent writes and revises as it goes | A workflow compiled at creation |
| Done | Your **goals**, transcribed from what you asked; a *final* reply meets them | The recipe's Done when, and the finish line |
| Where | Conversations tab (`~/conversations/<slug>`) | Dashboard (`~/routines/<slug>`) |

Everything else — the tool set, permissions, artifacts, the readable transcript — is shared.

## Starting a conversation

**Conversations → + new.** The only required field is the **first message**: the task, in your own
words. What you write becomes the conversation's working instruction, so say what you want produced
and what "done" looks like.

Optional, all on the same form:

- **Playbook** — seed the conversation from a saved **playbook** (a reusable one-shot brief). The
  brief becomes the instruction and your first message just *specializes* it — see the **Playbooks**
  guide. With a playbook picked you can even leave the message empty.
- **Project directory** — a folder the agent may read and edit. This is how a conversation works on
  a real codebase or document set.
- **Folder access** — extra folders beyond the project directory, granted **before the first reply
  fires**: read + write ones (also readable) and read-only ones, each picked with the server-side
  directory browser. They land on the conversation's config the same way an allow-forever folder
  grant does, so reply #1 already has the access instead of asking you mid-run. The instance's
  credential stores (its config dir, `~/.credentials`, `~/.ssh`, or a folder containing one) are
  refused here and in the header panel — as project directory too — exactly as on a routine.
- **Model** — start on a specific catalog model (picked by name), or the system default
  (switchable any time later). Every option shows the model's context window; one whose window is
  too small to run the harness at all is disabled — and the server refuses it too.
- **Shell** — off by default (the agent works through selftested utils); flip it on for the rare
  session that needs the escape hatch.
- **Admin** — arm the admin token for this browser session so the conversation starts with
  capability gating lifted (reply #1 included). The server re-checks the token on every request
  and never stores it.
- **Attachments** — drop in files (or paste a screenshot straight into the box).

## The reply cycle

A conversation is **one continuous run**, and every reply is a self-contained leg of it:

- You send a message → the agent works (each step visible in the transcript) → it **finishes with a
  reply**. That reply *is* the finish summary of this leg.
- A message can never fall between the cracks of a finishing reply (R108/F268): one that
  arrives while the model is finishing DEFERS the finish and is answered in the same leg;
  one that races past even that — the run finished in the instant between the web's
  liveness check and the file landing — is caught twice over: the message endpoint
  re-checks liveness AFTER writing (and wakes the run when it finished in between), and
  the daemon's post-finish reap sweeps the inbox for any still-unconsumed USER message and
  resumes the run itself. Report/trigger deliveries are exempt from the sweep — they keep
  their own read-on-next-run contract.
- You send another message → the same run **resumes in place** (with a fresh budget window, if
  you set any budget). Nothing is lost between messages; the files, the plan, the goals and
  everything the agent observed carry over (a conversation keeps no LEDGER.md: its record is its
  own transcript, which every reply replays).
- If you message while the agent is still working, it's delivered as an injection and **picked up at
  the next turn** rather than starting a new leg.

**What a resumed leg reads is what the previous leg read.** A resume rebuilds the message list
from the transcript (`history.replay_messages`), and every message it rebuilds comes from the
SAME renderer the live path used — `control.injected_message` for your messages,
`control.command_message` for a slash command and its result, `enginenote.message` for an
ENGINE NOTE, `format_observation` for everything the agent did. That is not tidiness: a
resumed leg whose prefix differs from the leg that wrote it by one label or one newline is
re-WRITTEN to the provider at 1.25x instead of re-read from its cache at 0.1x, and the visible
symptom is a token count that FALLS while the bill rises. Two specific repairs behind that rule:
an engine-authored note is recorded verbatim and replays as `ENGINE NOTE:` rather than as a
phantom "USER MESSAGE (injected mid-run)" carrying a stub, and the notes `boot` re-authors on
every leg (the resume framing, the setup-gap list) are marked not-replayable so they do not
stack one copy per reply.

**Each reply starts its cautions fresh; a resumed reply keeps its own.** The engine's
once-only interventions — an action HELD for a caution (emitting it again is the confirmation
to go ahead), a general rule's reminder, the one time a rule may set a finish aside, the claim
check's one objection per line, the warning before old context is archived — count once per
REPLY here, because each reply is a new task: an action you saw held and confirmed in one reply
can be held again in the next. A reply cut off before the agent could answer — a restart, a
crash, an abort — and then resumed is still the same reply, and keeps what it already
confirmed: the engine rebuilds those guards from the transcript (`engine/loop/guardscope.py`)
instead of starting them over. A scheduled routine keeps them for its whole run, every leg of
it.

**A reply ends when you have something, not after N steps.** The agent works until it reaches a
point worth handing you: a finished piece of the job, a verified deliverable, a decision only you
can make, or a genuine blocker. A single message can run for many turns when the job needs it — it
is not trying to answer quickly, it is trying to answer.

A new conversation has **no per-reply budget**: no turn, time, token or cost ceiling. What bounds
a reply is what you asked for (see *Goals and final replies* below). You can still set any ceiling
— turns, minutes, tokens, **dollars** (`max_cost`, a whole-$ cap on notional spend) and the
minutes a **blocking question** waits before the reply continues on its stated default
(`ask_timeout_min`) — on the composer before you start, **or in the header panel later**: both
surfaces carry all five, and the header's save sends all five, so none of them is frozen at
create. (Until D216 (c) the last two reached neither surface, which left the one run type with a
human driving it as the only one with no spend backstop at all.) A ceiling is a **backstop**
against a runaway, not a pace: when the agent nears it, it gets a warning and converges to the
nearest clean handover — it brings the working plan up to date and replies with honest
progress, not final, ending with an offer to continue. Say **continue** and it picks up right where
it left off, with a fresh window. And if the budget does run out mid-work, the agent still gets a
reserved final turn to write the reply itself — you never get an engine error where an answer
should be.

Because chat replies draw from a **reserved interactive pool**, a busy schedule never makes you wait
in line behind cron runs, and vice versa.

## Questions and approvals

When the agent needs a decision — a plain question, a util-change approval, a typed access
request — the question appears **twice, answering once**: pinned above the composer as the full
form (free text, ask-back, the timeout line), and inline in the chat where it was asked. For a
blocking question with options (approve/decline) or an access request, the chat bubble carries
the **one-click buttons** right there, so you can approve without scrolling to the panel or
switching to the Decisions page — all three surfaces settle each other the moment any one of
them answers. **Ask back** (the full form's reply that decides nothing yet — "why do you need
it?") works on every one of them, approvals and requests included: the agent sees your words at
once, answers, and asks again, and its new question replaces the open one. Nothing is approved
or granted by an ask-back.

An answer to a FINISHED conversation's question resumes it, so the answer is read (F39). One
filed while its LAST turn is still being taken used to be lost: the answer route saw a live
run and left the answer for a next turn that never came (two sat seven weeks, 2026-09-21).
The daemon's post-finish sweep now re-opens the conversation for it, exactly as it does for a
stranded message (`daemon/runner_state.stranded_input`) — and an answer that still has no
reader shows on the Decisions page as **Undelivered**, with *deliver now* and *settle without
a run*.

A proposed CONFIG change rides a decision the same way (`ask_user` with `config_patch`), and
**approve & apply** lands it where the engine resolved it: on this conversation when the patch
names no target, on a routine when it names one (`"routine": "<slug>"`, checked against the
installed routines when the agent asks). That button sits on the **pinned question card** as
well as on the Decisions page — a blocking question is answered where the run is waiting, so
its proposal has to be appliable there too (F807: it used to render as prose with no control,
and the operator was sent to another page to take a change he was being asked about here).
**Answering is not applying**, on either surface: the answer lands your words and the patch
waits for the button, so take the change first if you want it — the card tells you so, and the
waiting run is told the same.

A patch that reschedules carries a **friendly spec** — `{"schedule": {"friendly": {…}}}` — and
each cadence reads only its own keys:

| `frequency` | the keys it reads, beside `frequency`                                   |
|-------------|-------------------------------------------------------------------------|
| `manual`    | none — the routine fires only when someone clicks Run now               |
| `disabled`  | none — switches the routine off                                         |
| `hourly`    | `minute`, 0-59                                                          |
| `daily`     | `time`, `"HH:MM"` in the server's timezone                              |
| `weekly`    | `time`, and `weekdays`: a **list** of 0-6, **0 = Sunday** … 6 = Saturday |
| `monthly`   | `time`, and `day`, 1-31                                                 |
| `custom`    | `cron`, a five-field cron expression, stored as written                  |

`weekdays` is the one readers guess wrong, because it is the only plural key and the only list:
every Monday is `{"frequency": "weekly", "time": "18:00", "weekdays": [1]}` — not `weekday: 1`,
and not `hour: 18`, neither of which is in the vocabulary at all. A key no cadence has, or one
belonging to a **different** cadence, is a **422 naming it** and nothing is written: `daily`
reads only `time`, so `{"frequency": "daily", "weekdays": [1]}` once saved as a success and
then fired every day, with nothing saying the day list had been dropped. A misspelled
`frequency` is refused the same way rather than read as `manual`. The vocabulary itself lives
in `src/rsched/config/schedule.py` (`SPEC_KEYS`), read by the translator and by the patch model
(`src/rsched/settings/schedule_spec.py`) alike, so the refusal and the save can never disagree.

## The working plan

A scheduled routine gets its structure from a workflow compiled when you create it. A conversation
gets it the other way round: as soon as a request needs more than a handful of steps, or will span
more than one reply, the agent writes a **working plan** into `state/plan.md` — the goal in a line,
the ordered steps with their status, the decisions still open, and what it's waiting on from you.

The plan is put in front of the agent at the top of **every** later reply, so it — not the chat
scrollback — is what keeps a long job coherent. The agent revises it as the work teaches it: ticking
off what's done, re-ordering, adding what it discovered, dropping what turned out unnecessary. When
one step needs more detail than a few lines can hold, that step gets its own file under `stages/`,
read only when the step comes up. When the job is finished, the plan is deleted.

Two things follow from this that are worth knowing:

- **Redirect it freely.** The plan serves the conversation, never the other way round. Tell the
  agent the third step is wrong and it revises the plan and says so.
- **Big steps get decomposed.** A plan step that is large and self-contained is the agent's cue to
  run it as a child task with its own fresh context and budget, rather than spend this reply's
  context on it — so a long job doesn't degrade as it goes.

## The three panes

- **Left — conversations list.** One line per conversation (state dot, title, time); hover for a
  card with the snippet, tags, and status. A tag filter narrows the list. The pane folds to a rail.
- **Center — the chat.** Your messages and the agent's replies are the conversation; the tool work
  between them folds into one expandable group per reply, so you can read the outcome and expand the
  how only when you want it. Hover any message — yours, a reply, even a single step inside a work
  fold — and a **↩ refer-to** button primes the composer with it, messenger-reply style: your next
  message leads with a quoted `> re …` line the agent reads naturally, and the sent bubble shows the
  reference as a compact quote chip (✕ on the chip drops it before sending). Every reply's footer
  row carries a labelled **⑂ branch** control, always visible (below); its corner also carries
  ⧉ copy, ⟲ rewind to here and ⚑ flag as refusal (below). **⟲ takes
  the FILES back too**: a conversation is not a git repo, so each reply's close-out snapshots
  `artifacts/` and a rewind restores the newest snapshot at or before the turn it keeps —
  otherwise the conversation would go back while its deliverables kept whatever the discarded
  replies wrote. What was live is copied aside first (a rewind is itself an act you may regret),
  and the snapshots live in a dotted directory the artifact list never serves.
- **Right — artifacts + phases.** A **goals** card at the top — what you asked for and whether the
  newest reply delivered it (*Goals and final replies* below) — then the deliverables the agent
  produces, a live phase-graph card, and
  a **files** card — which files the run read / wrote / edited, per-path counts straight from the
  transcript (subtasks and your slash commands included), and a **scripts** card once the
  conversation keeps any (below). Also folds to a rail so the chat gets the width.

## Deliberation

The header's **⚙ capabilities & budgets** panel carries the **deliberation** slider — how much of
the model's thinking lands on paper as it works (conversations default to *standard*, like a
routine: what the last step taught it and why the next one; raise it to *deliberate* for says that
carry the context behind each step, including knowledge beyond the immediate inputs). A change
saves to the conversation and, when a reply is live, re-levels it at the next turn.

## Attachments

Attach files on the first message or any later one; paste an image directly into the message box and
it's attached automatically.

- **Text** files are read with the file tool.
- **PDFs and Office documents** (docx, pptx, xlsx) are *read* with the same file tool: it converts
  them to Markdown locally (the `doc-read` util, no network) and pages the result like any text
  file. The model is told it is reading a conversion — the layout is approximated — and which PDF
  pages are scans with no text layer; those are not transcribed unless it asks for OCR.
- **Images, and a PDF's pages as pictures,** are *seen* — shown directly to the model when it's a
  multimodal one, otherwise described via the vision util. (An attached image is usually shown to
  the model already; it can ask for another look.)
- **Other binaries** are handled by a fitting util.

## Slash commands — run actions yourself

You can run the SAME effect actions and global utils the assistant uses, straight from the
message box. Type `/` and the composer autocompletes; the **/ commands** button next to the
input opens the full reference (the actions your conversation's capabilities allow, plus
every global util with its usage line).

```
/util websearch "rust web frameworks" --json
/read_file notes/draft.md
/write_file notes/todo.md - call the bank
/edit_file notes/todo.md anchor="call the bank" replacement="called ✓"
/view_image shots/screen.png what changed here?
/util llm-complete summarize the pasted text in two lines
/memory_read env-quirks
/memory_write env-quirks about="server quirks" the NAS mounts read-only after backup
```

A command executes through the engine's normal action path — the same capability
enforcement, the same working-directory rules — and costs **no model turn**. Crucially,
**the speaking turn stays with you**: a message that only runs commands does not hand the
turn to the assistant, so you can run as many as you like (fetch a page, read a file, jot
a memory note) and the assistant stays quiet. It replies only when you send a plain
message — and then it sees everything your commands produced. The result of each command
appears in the chat as a command block; a malformed or disallowed command answers with its
usage line instead of failing silently. Loop-control actions (`child`, `wait`,
`ask_user`, `finish`, …) are deliberately not commands — they steer the assistant's run;
ask for them in plain words.

The same rule holds anywhere the turn is yours: if you resume a finished run (a conversation
reply, or a completed routine) with a command, it executes and the turn stays with you. It
does **not** apply to a routine's own scheduled execution — that is the routine's turn, not
yours, so its workflow always runs (a command you inject there is context for that run).

## Goals and final replies

What bounds the job is what you asked for, and the agent keeps it as **goals** — `b1`, `b2`, …, each
one checkable end state ("the login test passes ten runs in a row"). Before it starts on a request
it transcribes it with its `goal` action; every goal carries **your own words** it came from, and
the engine refuses a goal whose words it cannot find in something you wrote. The agent is the
scribe, never the author: it may sharpen "fix the flaky test" into a checkable outcome, but it
cannot invent a goal you never asked for. When you ask for more, it adds goals; when you change or
withdraw a request, it changes or drops the goal — only on words you wrote **after** the ones the
goal came from, so a goal is never quietly abandoned because it got hard. The working plan (above)
is the *how*; the goals are the *what*.

Every reply says whether it is **final**:

- **final** — it delivers what you asked: every open goal is met, each with its evidence. The
  agent may check a goal off as soon as it is met, or account for it in the final reply; either
  way the claim is checked against its own transcript (once — if it insists, its word stands and
  the disagreement is recorded). A final reply with a goal still open is refused.
- **not final** — it hands back before that: a finished step worth showing you, a question only you
  can answer, a blocker. The goals stay open, and the next reply picks them up.

The goals outlive every reply — the conversation is one continuous run — and the agent sees them at
the top of each reply. A ⟲ rewind or a ⑂ branch keeps exactly the goals its history had.

**Where you read them: the goals card.** The right-hand panel's **goals** card is the view of the
list — one line per goal: its mark (○ open, ✓ met, ✗ dropped), its id, and what it asks for. Hover
a line for the rest: the **evidence** a met goal rests on, **your own words** the goal was
transcribed from, and what a dropped goal was dropped on. Where the claim check objected to a met
claim and the agent's word stood, the objection is noted under the line as `disputed: …` — a
recorded disagreement, not a verdict. At the card's head sits the newest reply's own declaration:
*final reply*, or *handed back — N open*. A conversation that has transcribed no goal yet grows no
card at all.

The card is **read-only**: you change a goal by *saying* so in the conversation, which is what
keeps the agent the scribe of the list and never its author.

Routines use the same mechanism: a run you start with a **brief** gets it as goal `b1`, and
anything you ask for while it runs joins the list; its finish accounts for every open goal. A
routine's recipe names what one finished run leaves behind (its `## Done when`); its finish line
says when the routine is done for good — see the **Goal** group on the routine page.

## Artifacts — deliverables in the side panel

When the agent produces something that's more than a chat answer — a report, a generated page, a
chart, a data file — it writes it into the conversation's **artifacts** folder, and the right-hand
panel lists and renders it: HTML (sandboxed), Markdown, images, PDF, CSV, and JSON all display
inline. Re-writing the same filename updates the artifact in place. The agent names each artifact it
produced in its reply, so you always know what to look at.

## Live artifacts — interactive diagrams and charts in the chat

A diagram or chart renders **inline in the conversation**, not as a filename you have to open.
There are two forms and they render the same way:

* a fenced ```` ```live ```` block in a reply, drawn where it stands by the renderer its body is
  for: a [Vega-Lite](https://vega.github.io/vega-lite/) JSON spec (its `$schema` names
  vega-lite, or it carries `mark` or a composition key) is a CHART; a JSON object with
  `elements` is a GRAPH laid out by [Cytoscape](https://js.cytoscape.org) (`layout` defaults to
  `cose`, `style` and `height` are optional); anything else is a
  [Mermaid](https://mermaid.js.org) diagram source (`graph TD; A-->B;`). A JSON body that is
  neither chart nor graph gets the error card, never a Mermaid parse error about JSON;
* an `artifacts/<name>.live.html` file — a self-contained HTML document, shown where the write
  landed and listed in the artifacts panel like any other deliverable.

Both render inside a **sandboxed frame** (`sandbox="allow-scripts"` with no `allow-same-origin`):
its scripts run, and they can reach nothing of this console — not the page, not your bearer token,
not local storage, and not the API. That is what makes it safe for a model-written document to
carry its own script and for a third-party renderer to run at all. The frame reports its own
height, so a diagram is sized to its content instead of sitting in a scrolling box.

The renderers are **vendored**, not fetched from the internet at render time: they live under
`vendor/`, every file pinned by sha256 in `vendor/SOURCES.md`, and are served from the separate
`/vendor` path that only the sandboxed frame loads. Nothing under `static/` — the code this
console runs in its own origin — ever imports them: Mermaid, Vega with Vega-Lite and
vega-embed, and Cytoscape. A `.live.html` document loads the same files from those `/vendor`
paths.

When a diagram cannot be drawn — a source that does not parse, a renderer that is not served —
you get an **error card naming the reason with the source underneath**, never a blank box.

Rendering is **always on**, so an old transcript reads exactly as it did. The `charts` setting
(per routine or conversation) only decides whether the agent is *taught* the form: with it on, its
capabilities digest carries one line naming the ```` ```live ```` fence and the `.live.html`
document. Turn it on when you want diagrams asked for by default.

## Scripts — the conversation's own tooling

A conversation holds `scripts/` exactly as a routine does (operator, 2026-11-05, F833): when a step
repeats — a parse, a poll, a render — the agent writes it once as `scripts/<name>.py` and calls it
with the `script` action from then on, in the same jail and venv model as a routine's
(`<conversation>/scripts/.venv` for one that declares dependencies). The right rail's **scripts**
card lists them by name with their one-line summary — the same catalog the agent's own
capabilities digest names (`GET /api/conversations/{slug}/scripts`, the routine route's twin,
both reading `rsched/scripts.list_scripts`) — and is re-read when a reply ends, since a reply is
what writes them. A conversation's run page shows the same card. The card appears only once there
is a script; a failed read says so in the card rather than leaving it silently empty.

## Capabilities, budgets, and model

The same **⚙ capabilities & budgets** panel is offered in two places: on the **new-conversation
composer** (open it before you hit *start* — the first reply fires on create, so a permission,
budget, or deliberation level that must govern reply #1 has to be set there) and at the top of a
running conversation, where changes apply from the next reply (a reply already in flight is told
what changed and which part of it reaches it — F337):

- **Budgets** are **per reply**: turns, minutes, tokens and child tasks for each message, not the
  whole session. A new conversation has none but the child-task count (-1 = unlimited); set one
  as a runaway backstop, or to keep exchanges short.
- **Permissions** work exactly as they do for routines (see the *Rules, permissions & capabilities* guide). A
  conversation starts with the default set; the **shell** action is a one-click grant. Previous-run depth is
  greyed out — a conversation is one continuous run, so it doesn't apply.
- **Secret exposure** — which of the SHARED store's secrets this thread's util calls may
  receive, one three-state dial per name: *expose*, *withhold*, or *ask on first use* (the
  default — the engine asks you the first time a util call declares that secret). The same
  control a routine's settings page carries, and the way to settle a credential BEFORE anything
  asks for it; a change applies from the next reply. Each change writes that one name, so a
  decision landing from the Decisions page while the panel is open is never overwritten. The
  secrets themselves are managed in *Settings → Secrets*; credentials belonging to this thread
  alone go in **own secrets** below instead, where ownership is the grant and nothing is asked.
- **Granted forever / Declined access** — the two halves of what you have settled for this
  thread on the Decisions page, each readable and undoable from the panel itself. *Granted
  forever* lists what an **allow-forever** gave it (a central-store secret, the one kind of
  access with no switch of its own); *Declined access* lists what a **deny-forever** took away,
  which the engine then refuses without asking again. **remove** on either row returns that
  entity to **undecided** — asked again the first time it is needed — so a mis-click is never
  permanent in either direction. One row per press, so a decision you make while the page is
  open is never overwritten.
- **Model** switches from the line at the top. Change it any time; if a reply is in flight, it
  switches at its next turn boundary too. The picker labels every model with its context window
  (and flags tight ones); a model whose window minus its max output tokens leaves no room for
  input cannot complete a single turn, so the picker disables it and the server refuses it.
- **General rules** — the shared practices the conversation holds — are **picked on the composer**
  (F339), because reply #1 boots the moment you send: the state digest names each held rule with
  the moment it applies, read from `routine.yaml` at every boot. On a running conversation the
  picker still edits them, from the next reply onward.
- **Connections** (an OAuth account per provider) are pickable on the composer too, so the first
  reply can already act as that account instead of hitting an unbound connection and having to
  ask. Connect the accounts themselves in Settings → Connections.

Title and tags are generated for you from the first message and are editable inline.

## Topics, forking and branching

A conversation is at its best as **one conversation, one topic** — the shared context is what makes
later replies smart. If you drift onto something unrelated, the agent notices: it flags the reply as
a new topic and offers a **one-click fork** that starts a fresh conversation pre-filled with your
message. Take the fork to keep each thread's context clean.

That fork starts EMPTY. When you instead want to try a second approach **from where you already
are** — same history, same setup, without risking the thread you have — use the **⑂ branch**
control in the footer of the reply you want to branch from.

### Branching

**One click, with an optional instruction.** The reply's **⑂ branch** control opens one small
dialog: the branch's **name** (prefilled `"<this conversation> (branch)"`) and an optional **first
instruction**. Type the instruction and the branch starts working on it the moment it opens —
filed as its first message, exactly as if you had typed it there. Leave it empty and the branch
opens idle, waiting for you.

A branch forks the conversation at a turn you choose into a new one that inherits:

- the **config** — models, permissions, capabilities, rules, connections, folder access, budgets
  and deliberation;
- the **history** up to that turn, as a COPY — plus the `state/` and `attachments/` files that
  history refers to. It resumes as an ordinary continued conversation from turn one.

The original is **untouched**: a branch reads the same past but cannot rewrite it, so two lines of
work can run side by side and neither can damage the other. The header of each shows the family —
where a branch came from and at which turn, and which branches came off this conversation. A
branch OF a branch keeps the whole chain, not just its immediate parent, which is what lets ⚑ and
⟲ address an inherited reply correctly however deep the branching goes.

Branch a **finished** reply, not one in flight: the fork point has to be a settled turn.

### Handing a branch back

Branches are deliberately **not merged**. Two divergent histories cannot be interleaved into one
coherent conversation — the result would be a record of a conversation that never happened. Instead
a branch **hands its result back**: press **↩ hand back** (it appears only on a branch), write the
summary the parent should read, and the parent receives it as a message with the branch's
`artifacts/` copied into its own `artifacts/from-branch-<slug>/`. It reads exactly like a finished
background task reporting in, because it is the same thing: a child run returning a result.

The hand-back does not wake the parent — its next reply picks the message up. The branch keeps its
own conversation and can hand back again later; a second hand-back replaces the same artefact
folder. Nothing you did not put in `artifacts/` crosses over, and the parent's transcript is never
rewritten.

## Flagging a refusal (⚑)

When a reply declines what you asked, you can have it **redone on the conversation's
uncensored model** — which then carries the conversation (operator decision 2026-10-01). Every
reply carries a **⚑ flag as refusal** control beside ⟲ rewind in its corner, the engine's own
failure replies included: a provider's safety classifier refusing a turn on every model in the
fallback chain ends as one.

Clicking it opens a warning gate first, and the gate says exactly what will happen:

- **This reply and every reply after it are discarded** — archived beside the transcript
  (`runs/<ts>/rewind-<ts>.jsonl`, the same archive a ⟲ rewind writes), reversible by hand.
- **The message that produced it is re-sent**, verbatim — the gate quotes it — the way a
  typed message travels, attachments included.
- **The uncensored model answers it, and becomes this conversation's main model from now on**
  (`models.main` in its config; the other roles stay as they are). When the conversation has no
  uncensored model, the gate offers the model catalog — the list the model line offers — and
  the pick becomes both its uncensored and its main model; confirm stays disabled until you
  choose one.
- **Actions already taken after that point are NOT undone** — files written, messages sent,
  commits made stay as they are.

Which message is re-sent: whatever you sent before that reply's first step — usually the one
message you typed. A message you sent while the reply was working came after it began and is
discarded with it. The **first** reply's message is the conversation's first message, so
flagging the first reply cuts the conversation back to its very start and re-sends that message
(it then appears twice in the chat: once as the opening, once as the re-send). A reply that no
message opened — one that carried on after an interruption on its own — has nothing to re-send
and cannot be flagged.

Like a rewind, a flag needs a **settled** conversation: mid-reply it refuses and says so.

The flag stays **on the record**: a ⚑ line stands in the chat where it happened, naming the
discarded reply's turn, the model that wrote it and the model that took over (the engine
records it as a `refusal` transcript event, seam `operator`). The model never reads that line —
it reads only your message.

The engine's automatic refusal handling now hands a refused request to the routine's
uncensored model whole — its reply is the answer (operator order 2026-10-16, see the
**Endpoints** guide, *Refusal takeover*). The ⚑ flag stays the person's own stronger
seam: it discards the reply, archives everything after it, and makes the conversation's
uncensored model its MAIN model from then on — not for one request, for good.

## Working on a project

Point a conversation at a **project directory** and it can read and edit real files there. Its
**git-checkpoint** practice makes commits *in that external repo* — a checkpoint before risky edits,
one after coherent work, named in the reply — so your project keeps clean undo points even though the
conversation's own directory is unversioned. (Give it the directory as the project dir at creation,
or set it later under ⚙.)

## Playbooks

A good conversation can become a reusable capability. **Save as playbook** distills the session into
a generalized brief in the library; **Update playbook** folds a session's improvements back into the
playbook it started from; and the playbook picker seeds a new conversation from one. See the
**Playbooks** guide for the full loop.

## Deleting

A conversation is deliberately **unversioned** — deleting it is permanent (there's a confirm step).
If any of the work matters, make sure it landed as an artifact, or as a commit in a project
directory, before you delete.

The nightly backup (`deploy/backup.sh`) does **not** change that, and should not be mistaken for
an archive. It keeps *dated snapshots* — every night of the last two weeks, then one night a week
for eight weeks beyond — so a deleted conversation can be copied back out of any snapshot taken
on a night it still existed (`cp -a <root>/snapshots/<date>/conversations/<id> ~/conversations/`),
for as long as retention keeps such a night. One created and deleted between two nightly runs is
in none of them. Real, but not something to rely on.

## See also

- **Playbooks** — turn a conversation into a reusable one-shot brief, and reuse it.
- **Rules, permissions & capabilities** — how a session's conduct and capability are set.
- **Getting started** — routines, the scheduled counterpart, and the pieces both share.
