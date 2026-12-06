"""secret_util — a util-shaped stand-in for gap 4: one that NEEDS a secret in its environment.

The real utils read their credentials env-first (`os.environ["NAME"]`), which is the whole
reason a per-call micro-VM was chosen over the jail: a jail shares the host's environment, so
every util in a run can read every secret the run holds. This script is the smallest thing with
that same shape, so gap 4 can be measured without dragging a real credential into a probe.

It never PRINTS the secret. A probe that echoed it would put it on the serial console, which is
exactly the leak the gap exists to rule out — so what it prints is a digest, which the host can
compare against the digest of what it wrote while the value itself stays inside the guest.

usage:
  secret_util.py digest            read D170_SECRET, print {"sha256": …, "len": …}
  secret_util.py scan              report which D170_* names are visible, values never printed
"""

from __future__ import annotations

import hashlib
import json
import os
import sys

#: the one name this util declares a need for. `scan` reports anything else it can see, which is
#: the selectivity question: a jail would show it every secret the run holds, a per-call guest
#: should show it only this one.
DECLARED = "D170_SECRET"


def _digest() -> int:
    raw = os.environ.get(DECLARED)
    if raw is None:
        json.dump({"error": f"{DECLARED} is not in the environment"}, sys.stdout)
        sys.stdout.write("\n")
        return 3
    value = raw.encode()
    json.dump({"sha256": hashlib.sha256(value).hexdigest(), "len": len(value)}, sys.stdout)
    sys.stdout.write("\n")
    return 0


def _scan() -> int:
    visible = sorted(n for n in os.environ if n.startswith("D170_"))
    json.dump({"visible": visible, "declared_present": DECLARED in os.environ,
               "undeclared": [n for n in visible if n != DECLARED]}, sys.stdout)
    sys.stdout.write("\n")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in {"digest", "scan"}:
        sys.stderr.write(__doc__.split("usage:")[1].strip() + "\n")
        return 2
    return _digest() if argv[1] == "digest" else _scan()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
