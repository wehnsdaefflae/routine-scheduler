"""`python -m rsched.cli …` — how the daemon starts an engine process."""

import sys

from .parser import main

if __name__ == "__main__":
    sys.exit(main())
