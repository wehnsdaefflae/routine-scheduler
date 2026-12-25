"""The Library tab in one read: every document of every kind, with its lint problems beside it.

The problems come from one memoized lint of the whole library, so this page and any other
surface that badges a document cannot disagree about it.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Request

from rsched.config import (
    DEFAULT_BUDGETS,
    DEFAULT_DELIBERATION,
    DEFAULT_PERMISSIONS,
    DEFAULT_RULES,
)
from rsched.library import playbooks, reads, workflows
from rsched.library.repo import head_commit
from rsched.lint.reads import library_problems
from rsched.permissions.capabilities import CAPABILITY_ACTIONS
from rsched.reminders import curated
from rsched.settings import patterns
from rsched.web.routines.lookup import server_of

from .lookup import library_home

router = APIRouter(tags=["library"])


@router.get("/library")
def library_overview(request: Request) -> dict:
    """Every kind `lint.reads` walks, so no kind's problems go unserved, plus the defaults and
    the vocabulary the pickers and editors offer.
    """
    home = library_home(request)
    server = server_of(request)
    lint = library_problems(home)

    def with_problems(rows: list[dict], path_of: Callable[[dict], str]) -> list[dict]:
        return [{**row, "problems": lint.get(path_of(row), [])} for row in rows]

    return {
        "workflows": with_problems(workflows.list_workflows(home),
                                   lambda w: f"workflows/{w['file']}"),
        "rules": with_problems(reads.docs(server.rules_home), lambda r: f"rules/{r['slug']}.md"),
        "permissions": with_problems(reads.docs(server.permissions_home),
                                     lambda p: f"permissions/{p['slug']}.md"),
        "playbooks": with_problems(playbooks.list_playbooks(home),
                                   lambda p: f"playbooks/{p['slug']}/MAIN.md"),
        "patterns": with_problems(patterns.list_all(home),
                                  lambda p: f"patterns/{p['slug']}.yaml"),
        "utils": reads.utils(server.libraries_home),
        # Including a record the engine skips: a curated reminder holds actions in every routine
        # it reaches, and this is the one surface that shows it and can take it out again.
        "reminders": with_problems(curated.records(server.reminders_home),
                                   lambda r: f"reminders/{r['id']}.json"),
        # What a permission doc's `requires: actions:` may name: the editor offers exactly this,
        # so it never offers a box the save refuses.
        "capability_actions": list(CAPABILITY_ACTIONS),
        "default_rules": list(DEFAULT_RULES),
        "default_permissions": list(DEFAULT_PERMISSIONS),
        "default_budgets": dict(DEFAULT_BUDGETS),
        "default_deliberation": DEFAULT_DELIBERATION,
        "heads": {"workflows": head_commit(home)},
    }
