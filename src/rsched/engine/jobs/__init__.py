"""The JOB layer, engine-side (docs/jobs.md; the store is `rsched/fleet/jobs.py`): the run's
processing ledger and the gates that hold it to what it owes (`ledger`), the `job` action's verbs
(`ops`), and what a run reads about its jobs (`brief`).
"""
