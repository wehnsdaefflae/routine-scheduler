# Status pages — retired, and where a routine's own page lives

A routine publishes no status page. The Steward hub that served them is retired, and nothing reads
feedback or controls back from a page. What such a page carried has a place in the scheduler:

| what | where it is |
|---|---|
| what happened | the run's finish summary: `**Process:**`, how the run went, then `**Work:**`, the outcome and what is still open. The dashboard's one-line slot shows the Work part |
| a long result (a draft, a digest) | a file in the routine's directory, named in the summary |
| a decision the operator owes | an `ask_user` question: *blocking* when the run cannot do its work without the answer, otherwise *closing*, asked with the finish |
| the operator's feedback | an answer, or a message to the routine ([messages](messages.md)) |

[Prompt anatomy](prompt-anatomy.md) has the wording a run is given for the summary.

## A page that is a routine's interface

An application the operator uses, as opposed to a report about a run, lives on **routine-web**: a
separate container that serves one folder per routine, `/srv/routine-web/sites/<slug>/`. It is not
part of this repository and runs no routine code; what a page can do beyond static files is described
in its own repository.

A routine publishes by writing into its folder. Grant that by listing the folder among the routine's
own write roots ([rules and permissions](rules-permissions.md)).

**Archiving a routine does not remove its page.** routine-web serves every folder present, and an
archived routine can no longer write there. Archiving therefore names the folder, in the
confirmation and in `external_residue` (`EXTERNAL_SURFACES` in
`src/rsched/web/routines/lifecycle.py`), and removing it is the operator's step.
