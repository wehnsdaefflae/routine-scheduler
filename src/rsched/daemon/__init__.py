"""The always-on process around the engine: it fires runs, owns their processes, watches the
instance, and restarts itself onto new code.

A running engine is the single writer of its run's files. The daemon writes in a run dir only while
no engine is in it: the queued status and brief before the process exists, the admission gate's
record, and the close-out of a run that died without a finish.
"""
