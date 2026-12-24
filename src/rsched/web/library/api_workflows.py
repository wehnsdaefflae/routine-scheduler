"""Workflow library API: list with lint badges, content + git history, lint-gated edits,
delete. The user's levers over workflows are EDIT and DELETE — there is no accept/decline
gate; the routine-improver routine applies its changes directly (lint-gated, committed).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.core.paths import atomic_write
from rsched.git import libgit
from rsched.library import library_reads
from rsched.library.workflows import library
from rsched.lint.lint import (
    lint_permission_text,
    lint_rule_text,
    lint_workflow_py,
)

from . import api_library_utils

router = APIRouter(tags=["workflows"])


def _home(request: Request):
    home = request.app.state.server.libraries_home
    if not home.is_dir():
        raise HTTPException(503, f"workflow library not found at {home} — the daemon seeds "
                                 "it at boot")
    return home


def _workflow_file(home, slug: str):
    """The workflow file for a slug (`workflows/<slug>.py`), or None."""
    path = library.workflows_dir(home) / f"{slug}.py"
    return path if path.exists() else None


@router.get("/library")
def library_overview(request: Request) -> dict:
    """Everything under the Library tab: workflows, rules, permissions, patterns, playbooks,
    global utils — every kind `library_reads.lint` walks, so no kind's problems go unserved.
    """
    from rsched.config import (
        DEFAULT_BUDGETS,
        DEFAULT_DELIBERATION,
        DEFAULT_PERMISSIONS,
        DEFAULT_RULES,
    )
    from rsched.library.patterns import store as patterns_store
    from rsched.library.playbooks import playbooks
    from rsched.permissions.capabilities import CAPABILITY_ACTIONS
    from rsched.reminders import curated

    home = _home(request)
    server = request.app.state.server
    lint = library_reads.lint(home)
    return {
        "workflows": [{**w, "problems": lint.get(f"workflows/{w['file']}", [])}
                      for w in library.list_workflows(home)],
        "rules": [{**r, "problems": lint.get(f"rules/{r['slug']}.md", [])}
                  for r in library_reads.docs(server.rules_home)],
        "permissions": [{**p, "problems": lint.get(f"permissions/{p['slug']}.md", [])}
                        for p in library_reads.docs(server.permissions_home)],
        "playbooks": [{**p, "problems": lint.get(f"playbooks/{p['slug']}/MAIN.md", [])}
                      for p in playbooks.list_playbooks(home)],
        "patterns": [{**p, "problems": lint.get(f"patterns/{p['slug']}.yaml", [])}
                     for p in patterns_store.list_all(home)],
        "utils": library_reads.utils(server.libraries_home),
        # The CURATED consequence reminders (rsched/reminders/curated.py). A curated reminder
        # holds a matching action in every routine it reaches, so the one surface that must exist is
        # the one that shows what is in there — a record the engine skips included — and can take
        # one out again: the approval gate decides what gets IN, nothing else revokes it.
        "reminders": [{**r, "problems": lint.get(f"reminders/{r['id']}.json", [])}
                      for r in curated.records(server.reminders_home)],
        # what a permission doc's `requires: actions:` may name — the Library editor offers
        # exactly this, so it can never offer a box the PUT below refuses with a 422
        "capability_actions": list(CAPABILITY_ACTIONS),
        "default_rules": list(DEFAULT_RULES),
        "default_permissions": list(DEFAULT_PERMISSIONS),
        "default_budgets": dict(DEFAULT_BUDGETS),
        "default_deliberation": DEFAULT_DELIBERATION,
        "heads": {"workflows": library.head_commit(home)},
    }


def _docs_home(request: Request, kind: str):
    server = request.app.state.server
    if kind == "rules":
        return server.rules_home
    if kind == "permissions":
        return server.permissions_home
    raise HTTPException(404, f"unknown library doc kind {kind!r}")


@router.get("/library/{kind}/{slug}")
def library_doc_detail(request: Request, kind: str, slug: str) -> dict:
    from rsched.library import library_docs

    if kind == "utils":
        return api_library_utils.util_detail(request, slug)
    home = _docs_home(request, kind)
    content = library_docs.read_doc(home, slug)
    if content is None:
        raise HTTPException(404, f"no {kind[:-1]} {slug!r}")
    out: dict = {"slug": slug, "content": content,
           "log": library_docs.git_log(home, f"{slug}.md")}
    if kind == "permissions":
        # parsed requires: prefills the structured editor panel (see PUT below)
        import frontmatter as fm

        from rsched.permissions.capabilities import normalize_capabilities

        try:
            meta = fm.loads(content).metadata
        except Exception:
            meta = {}
        out["requires"] = normalize_capabilities(meta.get("requires"), label="requires",
                                                 requires=True)[0]
    return out


class DocBody(BaseModel):
    content: str
    # permissions only: the structured requires panel's value — merged into the doc's
    # frontmatter server-side, so the client never assembles YAML
    requires: dict | None = None
    # the token a `.../impact` preview returned, echoed back to confirm a breaking save
    impact_digest: str | None = None


# The Library tab is the SECOND writer of every library document (the engine's authoring
# actions are the first). Only the engine's path had an approval to hang a blast radius on, so
# a hand edit here reached every holder with nothing said. `impact_digest` is the confirm token
# that closes it: the client previews, the preview returns a digest, and the save carries it
# back. A library that MOVED in between yields a different digest and the save is refused —
# which is the point, since the whole hazard is a change nobody saw the consequences of.
_IMPACT_KIND = {"utils": "util", "rules": "rule", "permissions": "permission"}


def _impact_for(request: Request, kind: str, slug: str, content: str | None) -> dict:
    from rsched.setup.library_impact import impact

    server = request.app.state.server
    return impact(server, _IMPACT_KIND[kind], slug, content)


def _require_digest(request: Request, kind: str, slug: str, content: str | None,
                    supplied: str | None) -> None:
    """Refuse a save whose impact the caller has not seen (or saw before the library moved).

    Informational, not an approval: on the Library tab YOU are the authority, so a matching
    digest always passes and only a MISSING or STALE one stops. A save with no holders at all
    needs no token — there is nothing to have been shown.
    """
    from rsched.setup.library_impact import impact_lines

    result = _impact_for(request, kind, slug, content)
    if not result["breaks"]:
        return
    if supplied == result["digest"]:
        return
    # D222: a row can also be a holder that DECLINED what this change newly needs. That is not
    # a break and must not be worded as one — the operator decided it — so the headline says
    # "affects" and `impact_lines` carries each row in its own words.
    raise HTTPException(409, "this change affects routines that hold it: "
                        + "; ".join(ln for ln in impact_lines(result)[1:])
                        + f" — re-request the preview and save with impact_digest="
                          f"{result['digest']} to confirm")


class ImpactBody(BaseModel):
    """The preview's own body, because it asks a QUESTION rather than proposing a save: an
    absent `content` means DELETION, which `library_impact.impact` has always modelled and no
    caller could ask for — `DocBody.content` is required, so the most destructive case was the
    one the endpoint could not answer.
    """

    content: str | None = None


@router.post("/library/{kind}/{slug}/impact")
def preview_impact(request: Request, kind: str, slug: str, body: ImpactBody) -> dict:
    """Who holds this document; what would this content do to them (D-setup-coherence).

    Read-only: it writes nothing and decides nothing. The Library tab calls it before every
    save and before every delete, so the blast radius is seen rather than discovered.
    """
    if kind not in _IMPACT_KIND:
        raise HTTPException(404, f"unknown library kind {kind!r}")
    return _impact_for(request, kind, slug, body.content)


@router.put("/library/{kind}/{slug}")
def put_library_doc(request: Request, kind: str, slug: str, body: DocBody) -> dict:
    from rsched.library import library_docs

    if kind == "utils":
        return api_library_utils.put_util(
            request, slug,
            api_library_utils.UtilBody(content=body.content,
                                       impact_digest=body.impact_digest),
            _require_digest)
    home = _docs_home(request, kind)
    content = body.content
    if kind == "permissions" and body.requires is not None:
        import frontmatter as fm

        from rsched.permissions.capabilities import normalize_capabilities

        req, problems = normalize_capabilities(body.requires, label="requires", requires=True)
        if problems:
            raise HTTPException(422, "; ".join(problems))
        try:
            post = fm.loads(content)
        except Exception as exc:
            raise HTTPException(422, f"invalid frontmatter: {exc}") from exc
        post.metadata["requires"] = req
        content = fm.dumps(post, sort_keys=False)
    linter = lint_rule_text if kind == "rules" else lint_permission_text
    problems = linter(content, filename=f"{slug}.md")
    if problems:
        raise HTTPException(422, "; ".join(problems))
    _require_digest(request, kind, slug, content, body.impact_digest)
    library_docs.write_doc(home, slug, content.rstrip() + "\n")
    libgit.commit(home, f"edit {kind[:-1]} {slug} via web", paths=[f"{slug}.md"],
                  routines_home=request.app.state.server.routines_home)
    return {"ok": True}


@router.delete("/library/{kind}/{slug}")
def delete_library_doc(request: Request, kind: str, slug: str) -> dict:
    """Delete a rule (committed; a deleted SEED rule returns at the next daemon boot), a
    util (`kind=utils`) or a curated consequence reminder (`kind=reminders`) — both
    dispatch below rather than taking their own route, because a second DELETE under
    /library/… would be shadowed by this one, which is registered first.
    Permission docs are NOT deletable — they are the capability layer's conduct
    surface; edit them instead.
    """
    if kind == "utils":
        return api_library_utils.delete_util(request, slug)
    if kind == "reminders":
        return delete_global_reminder(request, slug)
    if kind == "permissions":
        raise HTTPException(400, "permission docs cannot be deleted — they are the "
                                 "capability layer's conduct surface; edit the doc instead")
    home = _docs_home(request, kind)
    path = home / f"{slug}.md"
    if not path.is_file():
        raise HTTPException(404, f"no {kind[:-1]} {slug!r}")
    path.unlink()
    libgit.commit(home, f"delete {kind[:-1]} {slug} via web", paths=[f"{slug}.md"],
                  routines_home=request.app.state.server.routines_home)
    return {"ok": True}


def delete_global_reminder(request: Request, rid: str) -> dict:
    """Remove one CURATED consequence reminder from the shared store.

    The counterpart to the approval that let it in. A global reminder holds a matching action
    in every routine at `reminders: global` — a cost paid in turns, by routines that never
    asked for it — so the ability to take one out again is not a nicety: without it a bad
    entry could only be undone by editing the library repo by hand.

    Per-routine tallies under `state/assists.json` / `state/reminders.json` are untouched:
    they are each routine's own evidence about what fired, and they age out with the routine's
    state rather than with the library's copy.
    """
    from rsched.reminders import curated, store

    server = request.app.state.server
    if not store.is_reminder_id(rid):
        raise HTTPException(400, f"not a reminder id: {rid!r}")
    if not curated.global_path(server.reminders_home, rid).is_file():
        raise HTTPException(404, f"no curated reminder {rid!r}")
    curated.delete_global(server.reminders_home, rid)
    libgit.commit(server.libraries_home, f"delete curated reminder {rid} via web",
                  routines_home=server.routines_home, paths=[curated.global_rel(rid)])
    return {"ok": True}


@router.get("/workflows/{slug}")
def workflow_detail(request: Request, slug: str) -> dict:
    home = _home(request)
    # `_workflow_file` returns the path only when it exists, and only ever builds
    # `workflows/<slug>.py` — a pattern is a Python file, so there is no second format to
    # report and no second existence check to make.
    path = _workflow_file(home, slug)
    if path is None:
        raise HTTPException(404, f"no workflow {slug!r}")
    rel = str(path.relative_to(home))
    return {"slug": slug, "content": path.read_text(encoding="utf-8"),
            "log": library.git_log(home, rel)}


class PutBody(BaseModel):
    content: str


@router.put("/workflows/{slug}")
def put_workflow(request: Request, slug: str, body: PutBody) -> dict:
    home = _home(request)
    server = request.app.state.server
    rules = library_reads.doc_slugs(server.rules_home)
    problems = lint_workflow_py(body.content, filename=f"{slug}.py", rule_slugs=rules)
    if problems:
        raise HTTPException(422, "; ".join(problems))
    rel = f"workflows/{slug}.py"
    atomic_write(home / rel, body.content.rstrip() + "\n")
    libgit.commit(home, f"edit {rel} via web", routines_home=server.routines_home,
                  paths=[rel])
    return {"ok": True, "head": library.head_commit(home)}


@router.delete("/workflows/{slug}")
def delete_workflow(request: Request, slug: str) -> dict:
    """Delete a workflow pattern (committed). Routines materialized from it are untouched —
    they own their recipes. A deleted SEED pattern reappears at the next daemon boot
    (sync_seed_library_docs restores missing seed docs). `converse` is undeletable: every new
    conversation is materialized from it BY SLUG (conversations.CONVERSE_WORKFLOW), so losing
    it breaks conversation creation until the next boot restores the seed.

    The guard used to name `clarify-instruction` instead, on the belief that creation ran it.
    Nothing ever did — the intake contract lives in the `create_routine` kind surface — while
    the pattern that IS read by slug had no guard at all.
    """
    from rsched.runs.conversations import CONVERSE_WORKFLOW

    if slug == CONVERSE_WORKFLOW:
        raise HTTPException(400, f"{CONVERSE_WORKFLOW} cannot be deleted — every conversation "
                                 "is materialized from it by slug")
    home = _home(request)
    path = _workflow_file(home, slug)
    if path is None:
        raise HTTPException(404, f"no workflow {slug!r}")
    path.unlink()
    libgit.commit(home, f"delete workflows/{slug}.py via web",
                  paths=[f"workflows/{slug}.py"],
                  routines_home=request.app.state.server.routines_home)
    return {"ok": True, "head": library.head_commit(home)}

