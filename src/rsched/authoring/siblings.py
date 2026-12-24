"""The routines an instance already has, as a new one's creation reads them."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import yaml

from rsched.core.paths import read_yaml


def routine_configs(routines_home: Path) -> Iterator[tuple[str, dict]]:
    """`(slug, raw routine.yaml)` per routine, in slug order. A file that is unreadable, is not
    YAML or is not a mapping is passed over: one broken sibling must not stop a creation.
    """
    for path in sorted(routines_home.glob("*/routine.yaml")):
        try:
            cfg = read_yaml(path, {})
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(cfg, dict):
            yield path.parent.name, cfg
