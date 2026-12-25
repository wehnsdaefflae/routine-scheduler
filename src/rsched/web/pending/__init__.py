"""The Decisions page's queued proposals. `proposals` lists them and routes each act by the
record's kind; one module per family carries it out: `creations` (a routine, a lane change),
`goal_reached` (a finish line that is reached), `owed` (work waiting on somebody) and
`recipe_revision` (a revision a run makes, never the web). `records` finds the proposal an act
names.
"""
