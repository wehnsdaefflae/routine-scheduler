# Playbooks

A **playbook** is a saved, generalized conversation brief: the procedure of a conversation that went
well, kept so the next conversation of the same kind starts from it.

- It is a **brief**, not a workflow. Every conversation runs on the same `converse` workflow; a
  playbook changes the instruction it starts from. It may also propose settings, and none of them
  takes effect before you confirm it.
- It is **generalized**: the pattern behind a conversation, not a recording of it. What changes
  between uses is a parameter.
- It lives in the **library**, versioned in git beside the workflows, rules and permissions, and
  travels with it when instances sync.

## The three moves

| move | where | what happens |
|---|---|---|
| **Reuse** | the picker above the message box of a new conversation | the playbook's brief seeds the conversation; your first message narrows it, or stays empty |
| **Capture** | **＋ save as playbook** under the composer, or the offer under a final reply | the system model reads the conversation and writes a new playbook |
| **Refine** | **⟳ update playbook**, in a conversation started from one | the same distillation, folded back into the playbook it came from |

Capture and refine commit straight to the library. There is no approval step: edit the playbook
afterwards, or restore it from git.

## Reuse: start a conversation from a playbook

1. Open **Conversations → + new** and unfold **Start from a playbook**. The folded line names every
   playbook, with the picked one first and the marked ones starred. An empty library shows no picker.
2. **Mark the ones you use.** The ☆ beside a row marks it, and marked playbooks come first — in the
   open list, in the folded line and in the Library tab. The mark is stored in the playbook's own
   `MAIN.md`, so it holds across a restart and in another browser, and a revision from a conversation
   keeps it. Clicking the star never picks the playbook, and nothing about an unmarked one changes.
3. Find the one you want. The search box matches every word against the title, the slug, the *when*,
   the axis and the tags, and Enter picks the first row left. A tag that two or more playbooks share
   is also a chip. A row shows the title, a **needs …** badge when its setup proposes a permission,
   the tags and the *when*; the picked row also shows what varies, and **start fresh instead** undoes
   the pick.
4. If the playbook declares a [setup](#the-setup-a-playbook-proposes), read it, untick what you do not
   want, and **confirm this setup** or **skip this setup**. Starting while it is unanswered is held,
   so a proposal is never dropped without a word.
5. Type a first message to narrow the brief, or leave it empty.
6. Start. The brief becomes the conversation's instruction, with your message as this conversation's
   specific request. What you confirmed goes through the same fields and checks as any other
   conversation's settings, so it grants no more than setting them by hand would.

The conversation remembers its playbook, which is what makes **update playbook** possible.

## Capture: save a conversation as a playbook

The system model reads the first message, your later messages, and the steps and replies of the
agent (the newest part, when the conversation is very long), and writes a playbook:

- your **final intent**: where you corrected the course, the correction wins;
- the **procedure** that worked, as imperative steps;
- the **axis**, with what should vary turned into `{{parameters}}`;
- a one-line **when** and a few **tags**.

The settings the conversation ran with are kept as the playbook's setup, connection accounts removed.

The console offers a save in two cases, one at a time (`src/rsched/readmodels/playbook_offer.py`):
under a reply that ended the conversation, and above the save button once a conversation has done
eight turns or more. A conversation started from a playbook is offered the update instead. The save
button is always there.

A save always creates a new playbook, its slug suffixed on a collision. The message that confirms it
names the slug and the axis; correct either in the Library tab.

## Refine: fold a conversation back in

If you started from a playbook and changed course — corrected the intent, added a step, dropped one —
**⟳ update playbook** revises that playbook. It keeps what still holds and changes what this
conversation showed should change. If the playbook has been deleted since, save a new one instead.

## The generalization axis

A playbook has to be specific enough to get the result in one go and general enough to serve every
case it is for. The **axis** names what varies.

> Saved from "clean up `sales.csv` and chart revenue by month", the axis is *the dataset and the
> chart*, which become `{{dataset}}` and `{{chart}}`. The method — load, clean, validate, chart, save —
> stays fixed and concrete.

## Anatomy of a playbook

A playbook is a folder, `playbooks/<slug>/`, with a `MAIN.md` that is always loaded and optional
detail files (`src/rsched/library/playbooks.py`):

```markdown
---
slug: research-and-report
title: Research a topic and deliver a cited report
when: You want a topic researched across multiple sources and written up as one cited deliverable.
tags: [research, report, web]
axis: the research TOPIC and the report's depth/format — the method stays fixed
updated: 2026-07-14
---

# Research a topic and deliver a cited report

## Parameters
- `{{topic}}` — the question or subject to research.
- `{{output}}` — the deliverable's format and location. Default: `artifacts/report.md`.

## Instructions
1. Restate `{{topic}}` as 3–6 concrete sub-questions…
2. …

## Notes / gotchas
- Recency matters: write "as of <date>" for anything that changes over time.
```

- `when` is the catalog line the picker and the Library list show.
- `bookmarked: true` is your own mark on it, written by the ☆ in the picker. It is the one key a
  write of the whole document does not clear, so revising a playbook from a conversation keeps it.
- **Instructions** are steps for a future agent, not an account of what happened.
- **Detail files** hold long material that `MAIN.md` points to with a line such as "read `<name>.md`
  when you need X". They are copied into the conversation, where the agent reads them on demand.

### The setup a playbook proposes

`setup:` is an optional front-matter block that says what the procedure presumes
(`src/rsched/library/playbook_setup.py`):

| key | holds |
|---|---|
| `permissions`, `rules` | slugs of library documents |
| `workdir` | the project directory, which becomes the first write root |
| `fs_write_roots`, `fs_read_roots` | folders |
| `connections` | provider names, never an account; you bind the account under *Connections* |
| `note` | what a person should know before confirming |

The block is untrusted input, so what reaches the page is limited:

- A key outside this table is dropped and named. A playbook cannot switch a capability on, only
  propose the permission that carries it.
- A slug the library does not hold is named as not offered.
- A `{{placeholder}}` path is listed for you to fill in, because offered as a value it would grant a
  folder nobody meant.
- It never carries credential material, since anyone who can read the library can read a playbook.

## Managing playbooks

**Library → Playbooks** lists every playbook with its lint problems, and opens `MAIN.md` for editing.
A save is refused unless it has a kebab-case `slug`, a `title`, a one-line `when`, an `axis`, at least
one tag and an `## Instructions` section. Detail files are written by the distillation and are not
edited there. Deleting removes the folder; git history keeps it.

The app ships starter playbooks for common kinds of work: research, mail, chat history, websites,
machine jobs, revising code, turning a need into a routine, funding proposals and manuscripts,
evaluating an AI-text detector, working through a paper, turning photos of a space into an inventory
and a plan, raising a document's score under a fixed evaluator, and changing the scheduler itself. A
daemon start installs each one the library lacks. It never overwrites one, and does not bring back one
you deleted.

## See also

- [Conversations](conversations.md): how interactive sessions work.
- [Rules and permissions](rules-permissions.md): how conduct and capability are set.
- [Getting started](getting-started.md): the pieces around routines and conversations.
