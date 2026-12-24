"""The JAIL-SIDE half of the gate checks: plain scripts, standard library only, that answer
each check kind of `gates/checks.py`.

The gate's jail mounts this directory and nothing else of `rsched`. `run.py` is the entry; it
puts this directory on the import path and imports its `kit_*` siblings by bare name, which is
why they keep that prefix. Nothing here imports `rsched`, and `ENTRY` is the package's whole
importable surface.
"""

from pathlib import Path

__all__ = ["ENTRY"]

#: The file the gate's preparation executes inside the jail.
ENTRY = Path(__file__).resolve().parent / "run.py"
