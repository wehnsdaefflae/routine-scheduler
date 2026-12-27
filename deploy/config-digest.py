#!/usr/bin/env python3
"""A digest of the resolved compose config, to compare two checkouts without showing the config.

The resolved config carries the tokens from `.env`, so only hashes and names are printed:

    docker compose config --format json | python3 deploy/config-digest.py

One line per service, network and volume, one per service's `build` (it reaches a container only
through a rebuild), and `total` over all of them. The order of binds, ports and the like does not
count; the order of a command's words does. `--without-build-arg NAME` leaves a build argument out,
to show that nothing else about a build changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys

#: Lists compose treats as sets: merging an override file changes their order and nothing else.
UNORDERED = frozenset({"cap_add", "cap_drop", "device_cgroup_rules", "devices", "group_add",
                       "ports", "profiles", "security_opt", "tmpfs", "volumes"})


def canonical(value: object, key: str = "") -> object:
    """`value` with every order that means nothing removed."""
    if isinstance(value, dict):
        return {k: canonical(v, k) for k, v in value.items()}
    if isinstance(value, list):
        items = [canonical(v) for v in value]
        return sorted(items, key=_text) if key in UNORDERED else items
    return value


def _text(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _digest(value: object) -> str:
    return hashlib.sha256(_text(canonical(value)).encode()).hexdigest()[:32]


def digests(config: dict, without_build_args: frozenset[str] = frozenset()) -> dict[str, str]:
    """Each part's name and digest, `total` last."""
    parts: dict[str, str] = {}
    for section, content in sorted(config.items()):
        if section != "services":
            parts[section] = _digest(content)
            continue
        for name, spec in sorted(content.items()):
            runtime = {k: v for k, v in spec.items() if k != "build"}
            parts[f"services.{name}"] = _digest(runtime)
            if "build" in spec:
                build = dict(spec["build"])
                build["args"] = {k: v for k, v in (build.get("args") or {}).items()
                                 if k not in without_build_args}
                parts[f"services.{name}.build"] = _digest(build)
    return {**parts, "total": _digest(parts)}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--without-build-arg", action="append", default=[], metavar="NAME")
    args = parser.parse_args()
    try:
        config = json.load(sys.stdin)
    except ValueError:
        config = None
    if not isinstance(config, dict) or not config.get("services"):
        print("no resolved config on stdin: `docker compose config --format json` prints one",
              file=sys.stderr)
        return 2
    for name, digest in digests(config, frozenset(args.without_build_arg)).items():
        print(f"{digest}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
