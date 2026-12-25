"""The daemon's standing checks: each asks one question about the instance, on its own cadence and
off the event loop, and files what it finds as a health event or a Decisions card.

No check may stop the scheduler: every entry point here catches what its own work raises. The
judgements live in lower packages; a watch owns only the cadence, the latch and the filing.
"""
