"""The run engine — the ONE agent loop in the system.

The workflow document is the harness: each turn the orchestrator model replies with JSON actions
(`actions/` is the contract), the engine runs them in order, appends each observation, and
repeats until `finish`. Every sub-package serves that cycle: `loop` the turn cycle and a run's
state; `prompt`, `context` and `observations` what the model reads; `models` getting a valid
action out of one; `actions`, `files`, `memory`, `jobs`, `goals`, `asks`, `children` and
`background` what an action does; `reminders`, `assists` and `oversight` what interrupts it;
`budgets` and `finish` how a run ends. `overhead` measures how much of a run was its task.
"""
