"""What a library save or delete would do to the routines that hold the document, and the
confirmation a breaking save owes.

There is one copy of every document, so a hand edit reaches every holder at its next run. The
preview returns a digest of its answer and the save carries it back: a library that moved in
between yields another digest, so nobody confirms consequences they were not shown.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.setup import library_impact
from rsched.web.routines.lookup import server_of

router = APIRouter(tags=["library"])

#: The route's kind, and the name `setup.library_impact` knows it by.
_IMPACT_KIND = {"utils": "util", "rules": "rule", "permissions": "permission"}


class ImpactQuestion(BaseModel):
    """The text to preview; an absent `content` asks about DELETING the document."""

    content: str | None = None


def _impact(request: Request, kind: str, slug: str, content: str | None) -> dict:
    return library_impact.impact(server_of(request), _IMPACT_KIND[kind], slug, content)


@router.post("/library/{kind}/{slug}/impact")
def preview_impact(request: Request, kind: str, slug: str, body: ImpactQuestion) -> dict:
    """Who holds this document, and what this content would do to them. Writes nothing."""
    if kind not in _IMPACT_KIND:
        raise HTTPException(404, f"unknown library kind {kind!r}")
    return _impact(request, kind, slug, body.content)


def require_digest(request: Request, kind: str, slug: str, content: str,
                   supplied: str | None) -> None:
    """Refuse (409) a breaking save whose impact the caller has not seen as it now stands.

    A confirmation, not an approval: on the Library tab the operator is the authority, so the
    current digest always passes, and a save that breaks nobody needs none.
    """
    result = _impact(request, kind, slug, content)
    if not result["breaks"] or supplied == result["digest"]:
        return
    # "affects", not "breaks": a row can be a holder that DECLINED what the change newly needs,
    # which is the operator's own decision. `impact_lines` words each row for what it is.
    raise HTTPException(409, "this change affects routines that hold it: "
                        + "; ".join(library_impact.impact_lines(result)[1:])
                        + f" — re-request the preview and save with impact_digest="
                          f"{result['digest']} to confirm")
