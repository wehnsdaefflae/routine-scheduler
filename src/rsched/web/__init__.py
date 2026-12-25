"""The web layer: the console's JSON API, its live WebSocket streams and its static frontend, served
by the process that also runs the scheduler.

`app` builds the application, `auth` decides who a request is, `routers` mounts the API,
`middleware` wraps it and `lifespan` runs what lives beside it. Every route is in a sub-package.

Ownership: the engine subprocess owns everything under a live run; the web layer owns a routine's
CONFIG and reaches a live run only through its `control.json`. `routines/busy` and
`routines/config_write` say what an edit does while a run is active, `routines/held_accepts` what a
settings accept does then.
"""
