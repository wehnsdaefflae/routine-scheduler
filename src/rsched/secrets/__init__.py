"""The credential stores an operator fills in the console: `store` reads and locked-writes the
central `secrets.env` and each routine's own `secrets.d/<slug>.env`. It depends on `core`
alone, so every package that injects, screens or names a secret reads the same two files.
"""
