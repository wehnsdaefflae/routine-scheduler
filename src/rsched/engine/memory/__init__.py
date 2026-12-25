"""What a run remembers, and how it finds it again.

`notebook` serves memory_read / memory_write over `.memory/`; `index` owns the INDEX.md line that
carries each note's subject and freshness; `memfields` is the two actions' own grammar. A read
can also search: `notegrep` inside one note, `runsearch` across the past runs. `notereads` counts
which notes runs use, and `recall` points a run at one that fits what it is doing. `notes` is the
separate, cheaper channel: the `note` side field, filed to `state/notes.md`.
"""
