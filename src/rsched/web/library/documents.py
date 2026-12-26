"""The `/library/{kind}/{slug}` routes: read, save and delete one rule, permission or util, and
delete one curated reminder.

`{kind}` matches every kind, so a second route of the same shape would never be reached: these
three handlers dispatch instead. Every write is lint-gated (a util's by its selftest), committed,
and refused until the caller has confirmed what it breaks.
"""

from __future__ import annotations

import frontmatter as fm
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.git import libgit
from rsched.library import docs
from rsched.lint.documents import lint_permission_text, lint_rule_text
from rsched.permissions.capabilities import normalize_capabilities
from rsched.reminders import curated, store
from rsched.web.routines.lookup import server_of

from . import utils
from .impact import require_digest
from .lookup import docs_home

router = APIRouter(tags=["library"])


class DocBody(BaseModel):
    """A save. `requires` is a permission's structured panel, merged into its frontmatter here so
    the client never assembles YAML; `impact_digest` is the preview's token, which confirms a
    breaking save.
    """

    content: str
    requires: dict | None = None
    impact_digest: str | None = None


def _declared_requires(content: str) -> dict:
    """What a permission document's frontmatter requires; empty when it does not parse, because
    a broken document must still open in the editor that can repair it.
    """
    try:
        meta = fm.loads(content).metadata
    except Exception:
        meta = {}
    return normalize_capabilities(meta.get("requires"), label="requires", requires=True)[0]


def _with_requires(content: str, requires: dict) -> str:
    """The permission document with its `requires:` replaced by the editor panel's value."""
    normalized, problems = normalize_capabilities(requires, label="requires", requires=True)
    if problems:
        raise HTTPException(422, "; ".join(problems))
    try:
        post = fm.loads(content)
    except Exception as exc:
        raise HTTPException(422, f"invalid frontmatter: {exc}") from exc
    post.metadata["requires"] = normalized
    return fm.dumps(post, sort_keys=False)


@router.get("/library/{kind}/{slug}")
def library_doc_detail(request: Request, kind: str, slug: str) -> dict:
    if kind == "utils":
        return utils.util_detail(request, slug)
    home = docs_home(request, kind)
    content = docs.read_doc(home, slug)
    if content is None:
        raise HTTPException(404, f"no {kind[:-1]} {slug!r}")
    out: dict = {"slug": slug, "content": content,
                 "log": libgit.git_log(server_of(request).libraries_home, f"{kind}/{slug}.md")}
    if kind == "permissions":
        out["requires"] = _declared_requires(content)
    return out


@router.put("/library/{kind}/{slug}")
def put_library_doc(request: Request, kind: str, slug: str, body: DocBody) -> dict:
    if kind == "utils":
        return utils.save_util(request, slug, body.content, body.impact_digest)
    home = docs_home(request, kind)
    content = body.content
    if kind == "permissions" and body.requires is not None:
        content = _with_requires(content, body.requires)
    linter = lint_rule_text if kind == "rules" else lint_permission_text
    problems = linter(content, filename=f"{slug}.md")
    if problems:
        raise HTTPException(422, "; ".join(problems))
    require_digest(request, kind, slug, content, body.impact_digest)
    docs.write_doc(home, slug, content.rstrip() + "\n")
    server = server_of(request)
    libgit.commit(server.libraries_home, f"edit {kind[:-1]} {slug} via web",
                  paths=[f"{kind}/{slug}.md"], routines_home=server.routines_home)
    return {"ok": True}


@router.delete("/library/{kind}/{slug}")
def delete_library_doc(request: Request, kind: str, slug: str) -> dict:
    """Delete a rule, a util or a curated reminder. A permission is refused: its document is the
    conduct half of a capability the engine still grants.
    """
    if kind == "utils":
        return utils.delete_util(request, slug)
    if kind == "reminders":
        return _delete_curated_reminder(request, slug)
    if kind == "permissions":
        raise HTTPException(400, "permission docs cannot be deleted — they are the "
                                 "capability layer's conduct surface; edit the doc instead")
    home = docs_home(request, kind)
    path = home / f"{slug}.md"
    if not path.is_file():
        raise HTTPException(404, f"no {kind[:-1]} {slug!r}")
    path.unlink()
    server = server_of(request)
    libgit.commit(server.libraries_home, f"delete {kind[:-1]} {slug} via web",
                  paths=[f"{kind}/{slug}.md"], routines_home=server.routines_home)
    return {"ok": True}


def _delete_curated_reminder(request: Request, rid: str) -> dict:
    """Take one curated reminder out of the shared store — the only way to revoke the approval
    that let it in. Each routine's own tallies of what fired are its evidence and stay.
    """
    server = server_of(request)
    if not store.is_reminder_id(rid):
        raise HTTPException(400, f"not a reminder id: {rid!r}")
    if not curated.global_path(server.reminders_home, rid).is_file():
        raise HTTPException(404, f"no curated reminder {rid!r}")
    if not curated.delete_global(server.reminders_home, rid):
        raise HTTPException(500, f"could not remove the file of {rid!r} — the reminder is still "
                                 "in force; check that the library is writable")
    libgit.commit(server.libraries_home, f"delete curated reminder {rid} via web",
                  routines_home=server.routines_home, paths=[curated.global_rel(rid)])
    return {"ok": True}
