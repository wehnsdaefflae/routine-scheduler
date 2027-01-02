# Conversations

A **conversation** is an interactive session with an agent. You write what you want, it works and replies, and you
go on from there. It runs on the same engine as a scheduled **routine**, with the same tools and permissions. The
difference is that you drive it, message by message.

Use a conversation for a piece of work you want to do now and together. Use a routine for work that recurs.

## Conversation vs. routine

| | conversation | routine |
|---|---|---|
| starts | when you write | on a schedule, a trigger or a click |
| lifetime | one continuous run, resumed for each reply | one run per fire; state is carried in files |
| instruction | your first message, or a playbook with your message | an instruction, compiled into a recipe |
| spine | a working plan the agent writes as it goes | a recipe with phases |
| done | your goals are met in a final reply | the recipe's *Done when*, and the finish line |
| budget | none by default; what you set counts per reply | per run |
| versioned | no; deleting is final | yes, in a git repository of its own |
| lives in | `~/conversations/<slug>` | `~/routines/<slug>` |

## Starting a conversation

**Conversations → + new.** Only the first message is required. It becomes the conversation's instruction, so say what
you want and what it looks like when it is done.

You can add files, pick a **playbook**, and arm **admin**. A playbook is a reusable brief: your message then only
specializes it and may stay empty ([playbooks](playbooks.md)). Admin sends the admin token with each message, which
lifts the capability limits. The server checks it every time and does not store it.

The fold **Before you start** holds everything that must be in force when the first reply starts, because that reply
starts as soon as you send:

| setting | default |
|---|---|
| model and effort per role | the instance's models. A model whose window leaves no room for input is refused |
| project directory | none; the agent works in the conversation's own directory |
| more folders, read-only or read and write | none. A folder that holds credentials is refused |
| budgets | no ceiling |
| deliberation: how much thinking is written down | `standard` |
| general rules | a routine's default rules without `decision-record`, with `git-checkpoint` |
| connections | none |
| permissions and capabilities | a routine's defaults; `shell` is off |

The conversation gets a title and tags from its first message. You can edit both.

## The reply cycle

**A conversation is one run, and each reply is a leg of it.** You send a message, the agent works, and it finishes with
its reply. Your next message resumes the same run. Files, plan, goals and everything it observed carry over. A
conversation keeps no `LEDGER.md`, because its transcript is its record.

**A message is never lost between two legs.** While the agent works, a message waits for its next turn, and until then
you can revise or withdraw it. A message that arrives as a reply ends wakes the conversation again: the server looks once
more after filing it, and the daemon checks the inbox after every reply (`stranded_input` in `daemon/runner_reap.py`). The
same check covers an answer to one of the conversation's questions.

**A resumed leg reads what the previous leg read.** The messages are rebuilt from the transcript by the functions that
wrote them the first time (`engine/loop/history.py`). One different character would make the provider's prompt cache miss,
and the whole history would be billed as new.

**Cautions count per reply.** The engine holds some actions once, for example for a reminder, and repeating the action
confirms it. In a conversation, that memory starts fresh with each reply, because each reply is a new task. A reply that was
cut off and resumed keeps it (`engine/loop/guardscope.py`).

**A reply ends when you have something**: a finished step, a verified deliverable, a decision only you can make, or a
blocker. It may take many turns. *Stop* ends it at the next turn boundary.

**A budget is a backstop, not a pace.** You can set ceilings for turns, minutes, tokens and dollars per reply, and how
long a blocking question waits. A ceiling for the whole conversation can be set at the start. Near a ceiling the agent is
warned and hands over what it has. If the ceiling is reached, one more turn is reserved for writing the reply. *Continue*
goes on with a fresh window.

Conversations have three run slots of their own (`INTERACTIVE_SLOTS`), so a busy schedule does not make you wait.

## Questions and approvals

A question from the agent appears where it was asked in the chat, and on the Decisions page. A blocking question also
stands above the message box. An answer in one place settles it everywhere. **Ask back** decides nothing: the agent
answers you, and its next question replaces the open one.

A question can carry a proposed config change, for this conversation or for a named routine. **Answering is not
applying**: the change is made only by *approve & apply*.

A proposed schedule is written as `{"schedule": {"friendly": {…}}}`. Each cadence reads its own keys:

| `frequency` | keys |
|---|---|
| `manual`, `disabled` | none |
| `hourly` | `minute`, 0 to 59 |
| `daily` | `time`, as `"HH:MM"` in the server's timezone |
| `weekly` | `time`, and `weekdays`: a list of 0 to 6, where 0 is Sunday |
| `monthly` | `time`, and `day`, 1 to 31 |
| `custom` | `cron`, with five fields |

A key the cadence does not read is refused by name (`SPEC_KEYS` in `config/schedule.py`). Every Monday is
`{"frequency": "weekly", "time": "18:00", "weekdays": [1]}`.

## The working plan

**A conversation's spine is emergent.** A routine follows a recipe compiled for it. Every conversation gets the same
`converse` workflow, which describes how to handle a message and says nothing about your task. The agent writes the
structure of the job itself, in `state/plan.md`, once a request needs more than a few steps or more than one reply: the
goal in a line, the steps with their status, the open decisions, and what it waits for from you. Do not compile a
workflow for a conversation. It would fix a structure before anyone knows the job.

The engine puts the plan, up to 60 lines, in front of the agent at the top of every later reply. The agent revises it
as it learns, gives a large step a file of its own under `stages/`, and deletes the plan when the job is done.

- **Redirect it freely.** Say that a step is wrong, and the agent changes the plan.
- **Large steps are handed to child runs**, each with its own context and budget ([child runs](child-runs.md)). A long
  job that should outlive the reply is detached instead ([background tasks](background-tasks.md)).

`tests/engine/prompt/test_state_digest.py` covers how the plan reaches the agent.

## The three panes

- **Left: the list.** One line per conversation, with a search and a tag filter. Hover for a summary.
- **Center: the chat.** The work between your message and the reply folds into one group. Every message has *copy* and
  *refer to*, which quotes it in your next message.
- **Right: the rail.** Goals, phase, child runs, files the run touched, background tasks, branches, artifacts and
  scripts.

**A question the conversation still owes an answer to stands in the chat**, whichever of its runs asked it.
A conversation is one run resumed in place and the thread shows the newest one, so a question left open by an
earlier run used to have a card on the Decisions page and nothing where you are sitting. It is answerable in
either place, and answering it anywhere settles it everywhere.

**A file the run looked at is shown, not named.** A step that opened a picture carries its thumbnail, wherever in the
conversation's directory the file lives — `state/`, a project folder, any root the conversation may read. The thread
asks the run's own file route for it, which opens what the conversation may read; the artifact panel's route is
narrower on purpose and serves `artifacts/` and `attachments/` alone. When a file cannot be served the row says which
door refused it and why, because "unavailable" on its own reads as though the model never got the bytes — and it did.

**A picture a reply WRITES is shown where the words are.** Markdown's image form works in a reply, in a message of
yours and in the text of a question or a decision card: `![the wide crop](artifacts/wide.png)` renders the picture
rather than the filename, and a web address renders the picture at that address. A file of the run's is fetched
through the same authed route the thumbnails use — so it never leaves this console — and one that cannot be served
says which door refused it, like any other file. A visual question is therefore asked with the thing in it, not with a
list of names.

Every reply also carries three controls. They need a finished reply:

| control | what it does |
|---|---|
| **⑂ branch** | continues from this reply in a new conversation |
| **⟲ rewind** | archives everything after this reply and reopens the conversation here |
| **⚑ flag as refusal** | discards this reply and has another model answer |

**A rewind takes the deliverables back too.** Each reply that leaves files in `artifacts/` stores a snapshot of that
folder, and the last 12 are kept. A file the snapshot before holds unchanged is stored once and named in both, so the
store costs the files that changed and not a copy of the folder per reply. A rewind restores the newest snapshot up to
that turn and sets aside what it replaces, for as long as that snapshot is kept (`runs/artifact_snapshots.py`). Other
files stay as they are.

## Attachments

Attach files to any message, or paste an image into the box.

- **Text, PDF and Office files** are read with the file tool, which converts the latter two to Markdown on this machine.
- **Images and the pages of a PDF** are shown to a model that takes them, and described to one that does not. PDF
  pages are shown only through an `anthropic` endpoint ([endpoints](endpoints.md)).
- **Other files** need a util that can read them.

A message takes at most 16 files of 25 MiB each.

**An answer to a decision takes files too** — the same picker, the same caps, in the thread and on the Decisions
page alike. A question about a thing is answered by showing the thing, so a photograph with
no words is a complete answer. The files land in the asker's own `attachments/`, where its run's `read_file` and
`view_image` resolve them; the run is told their paths in its digest and is shown the images themselves, exactly as it
is for a message's attachments.

## Slash commands — run actions yourself

You can run some of the agent's actions yourself. Type `/`, or open the list with **/ commands**:

```
/util websearch "rust web frameworks" --json
/read_file notes/draft.md
/view_image shots/screen.png what changed here?
/write_file notes/todo.md - call the bank
/edit_file notes/todo.md anchor="call the bank" replacement="called"
/memory_read env-quirks
/memory_write env-quirks about="server quirks" the NAS mounts read-only after backup
```

A command takes the same path as an action of the agent, with the same permissions, and costs no model turn. **The turn
stays with you**: the agent sees the results, and replies only to a plain message. A malformed command answers with its
usage. Actions that steer the run, such as `child`, `ask_user` and `finish`, are not commands; ask for them in words.

## Goals and final replies

**What bounds a job is what you asked for.** The agent writes it down as **goals**, `b1`, `b2` and so on: each one an
end state that can be checked, with the words of yours it came from. The engine refuses a goal whose words you did not
write, and lets a goal be changed or dropped only on words you wrote later. So the agent cannot invent a goal, or give
one up because it became hard. At most 12 are open at once.

Every reply says whether it is **final**:

- **Final**: every open goal is met, each with its evidence. The engine checks the claims against the transcript, and
  refuses a final reply while a goal is open. If the agent insists on a disputed claim, its word stands and the
  objection is recorded.
- **Not final**: it hands back earlier, and the goals stay open.

The **goals** card shows each goal, its evidence and any objection. It is read-only: you change a goal by saying so. A
rewind or a branch keeps the goals its history had. `tests/engine/goals/test_goals.py` covers the mechanism, and
`tests/ui/conversations/test_goals_card.py` the card.

## Artifacts — deliverables in the side panel

What is more than a chat answer goes into the conversation's `artifacts/` folder, and the rail shows it: HTML in a
sandbox, Markdown, images, PDF, CSV and JSON. Writing the same filename again updates the artifact.

### What an artifact page may do

An HTML artifact — in the viewer, in a tab of its own, or as a `.live.html` document — runs in a frame with
`allow-scripts` and never `allow-same-origin`, so its **origin is opaque**: it is nobody's origin, including its own.
That one fact decides the whole list.

| it may | it may not |
|---|---|
| run its own scripts, and load nothing from outside | reach the console's page, token or API |
| **save a file it made** (`allow-downloads`) | read or write `localStorage` or `sessionStorage` — **both THROW** |
| copy from a real click, with `document.execCommand("copy")` on a selection | use `navigator.clipboard` — it exists and is refused |
| keep everything in memory, for as long as the page is open | survive a reload, a rebuilt panel or a closed tab |

A page drawn from a ```live fence gets no `allow-downloads`: it holds a spec the console rendered, not work of the
reader's, and a reply should not be able to make the browser save a file. The list is measured, not asserted —
`tests/ui/files/test_artifact_viewer.py` runs a page that tries each one.

**The export pattern.** Because nothing persists, an interactive artifact — an editor, a form, a sorter — hands work
back at the moment the reader asks, and offers more than one way out:

1. **Download.** On a click, make a `Blob`, `URL.createObjectURL` it, click an `<a download="name.ext">`, then revoke
   the URL. This is the main path, and it is the one that was missing.
2. **A selectable `<textarea>`** holding the same text, so the reader can always select and copy by hand. It costs
   nothing and it works when everything else does not.
3. **Copy button**, in the click handler itself: select the textarea and call `document.execCommand("copy")`. Do it in
   the gesture — a copy attempted later, or through `navigator.clipboard`, is refused.

Never autosave to `localStorage` in an artifact: it throws, and a page built on it loses the session it meant to
protect. Write the state into the page's own DOM instead, and let the reader take it out by one of the three ways
above.

## Live artifacts — interactive diagrams and charts in the chat

A diagram or chart can be drawn in the chat itself. There are two forms:

- **A fenced block with the language `live`** in a reply. A [Vega-Lite](https://vega.github.io/vega-lite/) spec becomes a
  chart, a JSON object with `elements` a [Cytoscape](https://js.cytoscape.org) graph, and any other text a
  [Mermaid](https://mermaid.js.org) diagram.
- **A file `artifacts/<name>.live.html`**, a self-contained HTML document.

**Both run in a sandboxed frame** without the console's origin (`static/components/files/live-frame.js`). Their scripts
work, and can reach neither the page, nor your token, nor the API. That is what makes a document written by a model safe
to run. The renderers are vendored under `vendor/` and only this frame loads them. A drawing that fails shows the
reason and the source.

A `.live.html` document may also save a file, as any other artifact page may ([what an artifact page may
do](#what-an-artifact-page-may-do)); a fence may not.

Rendering is always on. The `charts` setting only decides whether the agent is told about these forms.

## Scripts — the conversation's own tooling

When a step repeats, the agent can keep it as `scripts/<name>.py` and call it with the `script` action, in the same jail
as a routine's script. The **scripts** card lists them.

## Capabilities, budgets, and model

The model line in the header switches models and efforts. The panel **⚙ capabilities & budgets** under it holds the
rest: budgets, folders, where its commands run, deliberation, the escalation ladder, permissions, connections, machines, secrets and general
rules. Each control saves by itself, and the next reply starts with the change. A reply in progress is told what
changed. At its next turn it takes over the budgets, the deliberation level, changed grants, the root check and an
added rule (`settings/configflow.py`), and a main or uncensored model picked in the header.

- **Secret exposure** decides per shared secret whether this conversation's utils receive it: *expose*, *withhold*, or
  ask on first use, which is the default. A secret of the conversation's own needs no such decision.
- **Granted forever** and **Declined access** list what you settled for good. *Remove* makes an entry undecided again.

The tool-call model can be chosen only when a conversation is created. See
[rules & permissions](rules-permissions.md) for what each permission allows.

## Topics, forking and branching

One conversation, one topic: shared context is what makes later replies good. When your message leaves the topic, the
agent says so and the reply offers a **fork**. A fork is a new, empty conversation with your message filled in.

A **branch** is different: it starts from where you already are, with the same history.

### Branching

*⑂ branch* asks for a name and an optional first instruction. With an instruction the branch starts working at once.

| the branch gets | it does not get |
|---|---|
| the whole configuration | the parent's `artifacts/` |
| the transcript up to that reply | its `scripts/`, `stages/` and memory notes |
| copies of `state/` and `attachments/` | what the history up to there cost |

The parent is not touched, and the two can go on side by side. The header names a conversation's parent and its
branches.

**A branch is a mode of the one child-run concept**, beside parallel and sequential children and an
oversight rung ([child runs](child-runs.md)): it works apart and hands back a summary with named files. It is not a second mechanism.

### Handing a branch back

Branches are not merged, because two different histories do not make one conversation. **↩ hand back** sends the parent a
summary you write, and copies the branch's `artifacts/` into the parent's `artifacts/from-branch-<slug>/`. It does not
wake the parent, whose next reply reads it. A branch can hand back again; its files then replace the earlier ones.

| tests | what they cover |
|---|---|
| `tests/runs/test_branches.py` | the fork, a branch of a branch and the hand-back |
| `tests/runs/test_branch_family.py` | a branch's state in the rail |
| `tests/web/conversations/test_handback.py` | the hand-back message |
| `tests/ui/conversations/test_reply_controls.py` | the controls on a reply |

## Flagging a refusal (⚑)

When a reply declines what you asked, *⚑* has it redone by the conversation's **uncensored model**. A dialog first says
what will happen:

1. This reply and everything after it are archived beside the transcript, as `rewind-<ts>.jsonl`.
2. The message that opened the reply is sent again, word for word, with its attachments.
3. The uncensored model answers it, and becomes the conversation's main model from then on. If there is none, you pick
   one.

**Actions already taken are not undone**: files written and messages sent stay.

What is sent again is what you wrote before the reply's first step. A message you sent while it was working is discarded
with it. Flagging the first reply sends the conversation's first message again. A reply that no message opened cannot be
flagged. The flag is recorded in the transcript as a `refusal` event; the model does not see it.

The engine also hands a refused request to the uncensored model by itself, for that one request
([endpoints](endpoints.md#refusal-takeover-the-uncensored-role---with-exponential-back-off)). The flag is your own, and
lasting. `tests/runs/test_refusal_flag.py` covers it.

## Working on a project

Give the conversation a project directory, and it reads and edits the files there. The `git-checkpoint` rule has it
commit in that repository before risky edits and after finished work, so the project has undo points although the
conversation itself has none.

## Playbooks

**Save as playbook** turns a session into a reusable brief. **Update playbook** folds what you improved back into the
playbook it started from. See [playbooks](playbooks.md).

## Deleting

Deleting a conversation removes its directory, its background tasks and its home in
[the virtual machine](machine.md), and cannot be undone. Keep what matters in a
project repository, or copy it out first. The nightly backup may still hold a copy, but only of a conversation that
existed on a night whose snapshot is kept (`deploy/backup.sh`).

## See also

[Playbooks](playbooks.md) · [Rules & permissions](rules-permissions.md) · [Background tasks](background-tasks.md) ·
[Getting started](getting-started.md)
