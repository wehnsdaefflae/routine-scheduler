"""The decision routes under `/questions`: what the Decisions page shows, and every act on a card.

One module per act on a decision, each with its own router, assembled here into the single router
the app mounts. `records` holds what they share: finding a decision's record, and announcing on
the bus that one changed.
"""

from __future__ import annotations

from fastapi import APIRouter

from . import a2ui, answering, attaching, delivery, listing, patch_verdicts, withdrawal

router = APIRouter(tags=["questions"])
for _mod in (listing, answering, attaching, delivery, patch_verdicts, withdrawal, a2ui):
    router.include_router(_mod.router)
