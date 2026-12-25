"""Observations: what an action's result says to the model on the next turn.

`capture` builds a command's result fields, `outcome` judges whether a result is a failure, and
`render` words any result — one module per family of kinds holds the sentences. The wording is
prompt surface (docs/prompt-anatomy.md) and a pure function of the stored observation, so a
resumed leg replays exactly what the live turn read.
"""
