"""`PATCH /api/settings/models/{name}/row` — the APPLY ROUTE for a decision's `model_row` patch.

The fourth `config_patch` surface, and the narrowest. A routine can measure a provider symptom
down to ONE catalog row and ONE leaf of it — a model serving a constrained-decoding grammar its
predecessor did not, a context window sized wrong — and until this route existed it could propose
that fix only as prose the operator retypes in Settings, which is the exact outcome the config
bridge exists to prevent. The role POINTERS were patchable and the rows they point AT were not.

**Why this is not simply `models` in the server allow-list.** That seal is deliberate and stays:
`SERVER_PATCH_FIELDS` names whole config.yaml blocks, so admitting `models` would admit writing
the entire catalog — creation and deletion included — from a decision card. What the operator
authorized is one leaf of one EXISTING row, so the surface is a route of its own with its own
allow-list, and a row this route cannot find is a 404 rather than a row it creates.

**Why the CREDENTIAL argument does not reach here.** The catalogs are sealed because an entry
carries key material. That is true of `EndpointConfig` — `api_key`, `key_env_file`, `key_var` —
and of nothing on `ModelConfig`, which is a pointer at an endpoint plus per-model attributes. The
reason is tested field by field rather than catalog by catalog, so `endpoints` stays
operator-only and this one does not.

**What it will not take.** `name` and `model` IDENTIFY the row, and `fallbacks` is a routing
chain: changing any of them is not adjusting a model but replacing it, so they are absent from
`configflow.MODEL_ROW_PATCH_FIELDS` and this route refuses them with the rest.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError

from rsched.config import ModelConfig
from rsched.config.store import rewrite_block
from rsched.settings.configflow import MODEL_ROW_PATCH_FIELDS

router = APIRouter()


class ModelRowPatch(BaseModel):
    """The row PATCH body — one optional field per proposable leaf.

    `extra="forbid"` so a key outside the surface is a 422 naming it, never a silently dropped
    field the caller is then told was applied: the Decisions page verifies the `updated` list
    against the keys it sent. `tests/test_configflow.py` pins these fields to
    `configflow.MODEL_ROW_PATCH_FIELDS` one-to-one, so the vocabulary the engine refuses against
    at filing time and the one this route accepts cannot drift apart.
    """

    model_config = ConfigDict(extra="forbid")

    endpoint: str | None = None
    context_tokens: int | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    multimodal: bool | None = None
    audio: bool | None = None
    video: bool | None = None


@router.patch("/settings/models/{name}/row")
def patch_model_row(request: Request, name: str, body: ModelRowPatch) -> dict:
    """Apply the named fields to one EXISTING catalog row and mirror the catalog back.

    ALL OR NOTHING, like every apply route here: each value is judged before anything is
    written, because a half-applied change settles the decision that proposed it as handled
    while part of it silently did not land.
    """
    server = request.app.state.server
    if name not in server.models:
        raise HTTPException(404, f"no model {name!r} — this route changes an existing catalog "
                                 f"row and never creates one")
    updates = body.model_dump(exclude_none=True)
    if stray := sorted(k for k in updates if k not in MODEL_ROW_PATCH_FIELDS):
        # Unreachable through `ModelRowPatch` (extra="forbid" and the pinning test), and checked
        # anyway: this route is the boundary, and a boundary that trusts its callers is not one.
        raise HTTPException(400, f"{', '.join(stray)}: not a proposable model-row field")
    if not updates:
        return {"ok": True, "updated": [], "problems": []}
    if (ep := updates.get("endpoint")) and ep not in server.endpoints:
        raise HTTPException(400, f"unknown endpoint {ep!r} — add it first")
    try:
        # The catalog's own model judges each value, so the config a restart loads can never
        # refuse what this route saved, and no bound is restated here to drift from it.
        ModelConfig.model_validate({**server.models[name].model_dump(), **updates})
    except ValidationError as exc:
        raise HTTPException(400, "; ".join(
            f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in exc.errors())) from exc

    def mutate(models: dict) -> None:
        row = models.get(name) or {}
        # An OFF modality bit is dropped rather than written, exactly as the CRUD route does:
        # `audio`/`video` inherit nothing, so a stored `false` would say what absence says.
        for field, value in updates.items():
            if field in ("audio", "video") and value is False:
                row.pop(field, None)
            else:
                row[field] = value
        models[name] = row

    return {"ok": True, "problems": rewrite_block(server, "models", mutate, "models"),
            "updated": sorted(updates)}
