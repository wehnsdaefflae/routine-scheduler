"""Making things the system model writes: a routine from a workflow pattern, or a new pattern.

`scaffold` creates a routine directory. Its recipe comes from `decompose`, the pattern applied
to the task (`recipe` is what such a recipe is on disk); its outcome from `outcome_contract`
and `outcome_stub`; its description from `describe`. `draft` adds a pattern to the library.
A run reads only the materialized markdown, never the pattern.
"""
