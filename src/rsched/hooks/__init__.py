"""Hooks — the one record behind reports, consequence reminders, run injections, run-tree
messages, maintenance items and one-shots, and the instance-wide stream that answers "what
hooks exist here" across all of them.

`model` is the record, its vocabularies and the addressee grammar; `store` the append-only
stream `.control/hooks.jsonl`, its writers and its incremental reader; `mirror` the rows of
the mechanisms whose own store is still the truth. The package depends on `core` alone.
"""
