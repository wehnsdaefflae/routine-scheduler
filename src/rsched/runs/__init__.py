"""A routine's RUNS on disk: the catalog of routines and their runs (`registry`), a run's
transcript and where it may be cut (`transcript`, `rewind`), its kind (`runkind`) and brief
(`brief`), what it read and wrote (`fileactivity`) and why its process died (`deathcause`,
`abortmark`); conversations and their branches (`conversations`, `branches`) with the one
hand-back path (`handback`); what a finished run leaves behind — the ledger (`ledger`), the
usage stream (`usage_stream`), the gate verdict (`gate_history`) — and what may follow it:
retention (`retention`), undo (`undo`, `artifact_snapshots`), a recipe revision (`revise`),
and the finish line with the retirement it leads to (`finishline`, `retirement`).
"""
