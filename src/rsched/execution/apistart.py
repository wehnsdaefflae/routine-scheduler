"""Starts a script that uses the scheduler's API: `python apistart.py <script> [args]`.

It runs from inside the engine's own package and imports `rsched` from there before the script
does, so every `rsched.…` the script imports is that engine's, whatever its interpreter has
installed. Only this process is affected: the utils a script calls run on interpreters of their own.
"""

import sys
from pathlib import Path


def _become(path: str) -> None:
    """Pin `rsched`, then run the script at `path` as this process's main program."""
    sys.path[0] = str(Path(__file__).resolve().parents[2])
    import rsched  # noqa: F401 — found only once the engine's folder leads the path
    # The engine's folder leaves the path again: where it is a site-packages, it would put the
    # engine's packages before the script's own.
    sys.path[0] = str(Path(path).resolve().parent)
    del sys.argv[0]
    code = compile(Path(path).read_bytes(), path, "exec", dont_inherit=True)
    main = vars(sys.modules["__main__"])
    kept = {name: main[name] for name in ("__name__", "__builtins__", "__spec__", "__loader__",
                                          "__package__")}
    main.clear()
    main.update(kept, __file__=path, __doc__=None)
    exec(code, main)  # noqa: S102 — the routine's own script, in the jail this process is in


if __name__ == "__main__":
    _become(sys.argv[1])
