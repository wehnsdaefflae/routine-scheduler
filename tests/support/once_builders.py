"""A one-shot routine on a server's routines home, enabled or not."""

from __future__ import annotations

import yaml


def once_routine(server, slug="oneshot", *, enabled=True):
    """An unscheduled routine on disk, for a one-shot to fire."""
    d = server.routines_home / slug
    (d / "inbox").mkdir(parents=True, exist_ok=True)
    (d / "main.md").write_text("# main\n", encoding="utf-8")
    (d / "routine.yaml").write_text(yaml.safe_dump({
        "slug": slug, "name": slug, "enabled": enabled,
        "description": "one-shot test routine",
        "schedule": {"cron": "", "tz": "Europe/Berlin"},
    }), encoding="utf-8")
    return d


# The names these builders had; an importer still using one moves to the name on the right.
_routine = once_routine
