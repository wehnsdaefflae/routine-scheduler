"""The run gate: model-free admission of an automatic fire (docs/run-gates.md).

A gated fire becomes a run when ANY reason or check reports work, and is skipped only when
every one answered "no work"; what cannot be established counts as work. `admission` decides
and records; `child` asks one question of a killable child process, in which `prepare` builds
the jail; `builtin` and `baseline` are the reasons asked before any check; `next_gate` picks
whose checks a fire asks; `checks` is their vocabulary and `kit/` answers them inside the jail;
`admit_script` governs a routine's own `scripts/admit.py`.
"""


class GateError(Exception):
    """Admission failed: never interpret an error as permission to skip or run."""
