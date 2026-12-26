---
effect:
  with: secures a local undo point before it edits a project repo, then names it in its summary
  without: edits in place with no undo point — the engine versions no project repo it was granted
  when: it has write access to a git project whose history you care about
assists:
  - id: before-the-first-repo-edit
    moment: pre-action
    predicate: uncheckpointed-repo-write
    payload: hold
    line: >-
      This edit lands in a git repo the engine does not version. If its tree has uncommitted
      changes, commit a local checkpoint naming what you are about to do; if it is clean, its
      current commit is the undo point — note it. Then emit this edit again.
tags: [git, safety, undo]
---
# rule: git-checkpoint — an undo point before you edit a project repo

The engine commits a routine's own directory at run end. It versions no project repo you were
granted and no conversation directory, so an edit there has no undo unless you make one. Use
the version-control capability in your catalog; note in your memory which one worked.

Your own directory is covered only from run to run: mid-run, its committed state is what earlier
runs left. Before you overwrite something there that this run wrote and you cannot cheaply
rebuild, secure it the same way.

- **Secure an undo point before the first edit.** If the tree has uncommitted changes, make a
  local commit named "checkpoint: <what you are about to do>". If it is clean, its current
  commit already is the undo point — note it and go ahead; an empty commit adds nothing.
- **Commit work you found uncommitted, as you found it, first.** A run that died, a half handed
  to a later run: nothing could restore it. Say whose it is and that it is unfinished, before
  you add anything of your own.
- **Checkpoint again before any risky multi-file change.**
- **Commit each coherent piece of work** with a message saying what changed and why — that
  commit is the reviewable unit. Look at what is staged and name the paths you changed: a
  sweep-it-all commit ships someone else's half-staged files or a test run's output under your
  message. Only a tree you created clean for this one change needs no naming. Keep a tool's own
  output outside the tree it tests.
- **Name your undo points in your summary,** so the user knows they exist. Say in the same
  sentence what they do not cover: naming the commits alone claims that all of the work can be
  taken back.
- **Discard a botched attempt by restoring** the repo, or only the files you touched, to the
  undo point; say so, then try differently. Save the discarded work in the same step, in a place
  that is yours alone: never the stash, which all working trees of the repository share.
- **A deliberate revert is undone in the same step.** When you revert a working change to watch
  a check fail or to tell two causes apart, put it back in that same command and confirm the
  tree is back.
- **A checkpoint stays local.** Push only when your instruction or the user asks for it.
- **Say when there is no repo.** If a directory you edit is not under version control, say so
  the first time you touch it: the user should know those edits are unprotected.
- **An undo point covers the layer it versions and no other.** Reverting code does not revert
  the interpreter, the packages, the mounts or how the thing is started. Say which layers yours
  holds before you call a change revertible. Where the change needs another layer, move what
  changes into files you own, or say plainly what cannot be undone.
