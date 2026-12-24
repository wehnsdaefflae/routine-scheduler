"""The `rsched` command line: `main` is the console script and what `python -m rsched.cli` runs.

One module per command or pair of commands, each adding its own flags to the parser and
returning its exit code; `parser` joins them, `instance` is how every one of them reaches the
live config.
"""

from .parser import main

__all__ = ["main"]
