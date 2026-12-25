"""The turn loop and what one run carries through it.

`runtime` is the entry (`runend` books a finished run), `loop` the turn cycle, `run_context`
the run's state and `status_snapshot` its status.json. `construct` builds a loop's state and
`boot` its first prompt — fresh, or resumed from `history` with `guardscope` and
`unknownoutcome`. At a turn boundary: `control`, `switches`, `feeds`. Around an action: `hold`,
`repetition`, `wrongturn`, `finishreserve`. Engine-authored prompt text: `enginenote`,
`freightnote`, `turndebris`. `archival` + `historyarchive` file the elided middle; `buildskew`
and `rulereplay` stand alone.
"""
