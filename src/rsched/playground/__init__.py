"""The PLAYGROUND — an experimental retrieval layer that runs inside a conversation whose own
`routine.yaml` carries `playground: {on: true}`, and nowhere else (docs/playground.md).

It tests whether the helper stores (utils, memory notes, reminders, rules) can be served by ONE
retrieval layer queried with a turn's own COMPONENTS — `A` the action, `O` the observation, `R`
the reflection, `I` the intention. What is indexed is each item's CONDITION: the text saying
WHEN it applies, never its payload. `stores` reads the conditions, `scoring` ranks them,
`features` declares the experiments and `runtime` is the one function the engine calls.
"""
