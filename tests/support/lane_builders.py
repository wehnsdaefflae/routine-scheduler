"""Lane builders: a routine to put in a lane and the member record that names it."""

from __future__ import annotations

import yaml


def m(slug: str) -> dict:
    """A lane member record."""
    return {"slug": slug}


def lane_routine(server, slug, *, enabled=True):
    """An unscheduled routine on disk, for a lane to name."""
    d = server.routines_home / slug
    (d / "inbox").mkdir(parents=True, exist_ok=True)
    (d / "main.md").write_text("# main\n", encoding="utf-8")
    (d / "routine.yaml").write_text(yaml.safe_dump({
        "slug": slug, "name": slug, "enabled": enabled,
        "description": "lane member test routine",
        "schedule": {"cron": "", "tz": "Europe/Berlin"},
    }), encoding="utf-8")
    return d


# The names these builders had; an importer still using one moves to the name on the right.
_routine = lane_routine
