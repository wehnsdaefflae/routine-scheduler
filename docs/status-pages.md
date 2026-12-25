# Status pages — retired, and where a routine's own page lives

**The Steward hub is retired (operator, 2026-10-28), and so is its host (2026-12-03).** Routines
no longer publish a status page, and nothing reads feedback or controls back from one. What a
page used to carry now has two homes inside the scheduler:

- **What happened** is the run's own finish summary, in two labelled parts: `**Process:**` — how
  the run went, the mechanics behind it (what it read and checked, what failed, what was out of
  reach) — then `**Work:**` — the task: its outcome with numbers, names and links, its conditions
  and consequences, what is still open. A long artefact (a draft, a digest, a packet) stays a
  FILE in the routine's directory and the summary names its path. The schema and the finish
  gloss ask for exactly this (docs/prompt-anatomy.md §5), and the dashboard's one-line slot shows
  the Work part (`static/lib/md.js` `outcomeLine`).
- **What waits on the operator** is an `ask_user` decision, in the class the engine already
  defines (`messages/askclass.py`): a BLOCKING one (`blocks_work`) the moment a run cannot do the
  work it was fired to do without the answer, every other one CLOSING — batched into one ask just
  before the finish, its answer shaping the next run. A page's sign-off, hold control or go/no-go
  is one of those two now; its free-text feedback is an answer or an inbox message.

The engine pieces that existed only for the hub went with it: the hub-tab identity field (and
its contract line), the hub-feedback run-gate check and the `steward-publishing` permission; the routine `steward-hub-maintainer` that kept the kit was archived. The two pages
that outlived the hub left the host with it, and the PHP kit they were built on left the library.
The kit, its contract and the hub's history are in git.

**A page that IS a routine's interface** — an app the operator uses, not a report about a run —
lives on **routine-web**: a separate container on this box that serves one folder per routine,
`/srv/routine-web/sites/<slug>/`, at `https://apps.markwernsdorfer.com/<slug>/` to the home
network only. It runs no routine code; what a page can do beyond static files (a feedback drop,
an append-only log it reads back, image uploads, an allow-listed model call) is that server's
own generic interface, documented in its own repository. A routine publishes by writing into its
folder, which it holds as a write root in its own `routine.yaml`. A page that must be PUBLIC
gets its own host instead (`birthday-admin`'s guest and admin pages are on their own site,
published from the routine's git remote).

**Archiving does not remove a site.** routine-web serves every folder present, so an archived
routine's page stays reachable until its folder goes. Archiving names that folder — it is the
routine's own granted root — in the toast and in `external_residue`
(`web/routines/lifecycle.EXTERNAL_SURFACES`), as the operator's to remove.
