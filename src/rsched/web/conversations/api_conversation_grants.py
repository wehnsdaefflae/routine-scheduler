"""A CONVERSATION's GRANTS surface — both halves of its `grants:` mapping, read and written one
row at a time: the deny-forever tombstones (F783), the allow-forever grants it HOLDS (D216
rank 1), and the SHARED-store exposure it is given in advance (D216 part a).

The third came last and is the only write here that CREATES a row. The two clears could only
remove one that already existed, so the exposure decision for a conversation was reachable only
by the engine asking at first use, while a routine's settings page has carried a three-state dial
per store secret since D103 (`static/views/routine-config-access.js`). `…/secret-exposure` is
that dial for a conversation: expose, withhold, or back to undecided. It is class-locked — the
entity id is BUILT from a validated store NAME (`_secret_entity`), so it can reach no row of any
other class and the two clears' sign lock stands untouched.

The allow half came second and closes the rest of the gap. F783 gave the operator the denials;
a `grants:` TRUE row — what a Decisions `allow_forever` writes for the one class with no native
switch, `secret:` (`entities.TRUE_ROW_CLASSES`, `grants_apply.apply_forever`) — stayed invisible
on every surface the console has. The engine honours it for a conversation exactly as for a
routine (`engine/asks/exposure.secret_state` reads the row and the util call receives the value),
so the operator could not read what a thread had been granted and could not take it back short
of hand-editing routine.yaml. The ROUTINE page shows its allow rows in *Secret exposure* and can
set one back to "ask on first use"; no conversation had either. Clearing a held row returns the
entity to UNDECIDED — asked on first use — which is the one state reachable from this surface:
the two clears are sign-locked (`_stored_key(..., value=...)`), so neither can do the other's
job and the grant half can never be used to lift a denial.

A Decisions-page `deny_forever` writes one uniform `{entity: false}` row into the answering
subject's own routine.yaml (`grants_apply.apply_forever` → `config.routine.record_grants`), and
the engine then refuses that entity and stops asking for it. The mechanism is identical for a
routine and for a conversation — but the only editor that ever REMOVED such a row was the
ROUTINE page's "Declined access" block (`static/views/routine-config-access.js`), which no
conversation has, and `grants` was absent from `CONVERSATION_PATCH_FIELDS` while
`ConversationPatch` forbids extras, so even an API caller was refused. One mis-click denied a
capability to that conversation for the life of the thread, with nothing in code or docs saying
why conversations were excluded — because nothing was: the exclusion was an omission.

Two shapes were available and this is the narrower one:

* A parallel ROUTER rather than a widening of `routines/lookup.routine_info` across homes — the same
  split D216 rank 1 made for a conversation's own secrets (`routines/secrets.py`).
  Widening the lookup would admit conversations to every `/routines/{slug}/*` surface at once.
* CLEAR ONE ENTITY rather than a wholesale `grants` replace (which is what the routine page's
  PATCH does). The routine page can replace the mapping safely because it is a DRAFT the
  operator accepts, re-read when a decision lands while the page is open (F193). A
  conversation's capabilities panel has no draft and no accept — every card writes on click —
  so a replace there would silently drop whatever row arrived in between, and the rows written
  into that same mapping include `secret:` ALLOW-forever grants (the one class with no native
  switch). Clearing one named row cannot do that.

The safety property of this surface is that it only ever LOOSENS a denial: a cleared row
returns the entity to UNDECIDED (asked on first use / requestable again), exactly as the
routine page's remove button does. It can grant nothing, which is why it needs no capability
cascade — and it is still operator-only, because `app.ROUTINE_TOKEN_MUTATIONS` is empty, so no
run can clear the denial the operator set on it.

A row is matched AS STORED, with the canonical spelling tried as well: `grants:` rows are
canonicalized where a request enters (`entities.parse_entity` expands fs-* paths), while a
hand-edited file may carry any spelling, and a row the operator can SEE has to be a row the
operator can remove.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from rsched.core.paths import atomic_write_yaml, read_yaml
from rsched.permissions.entities import parse_entity
from rsched.web.routines.live_signal import signal_config_change

from .conversations_common import conversation_info

router = APIRouter(tags=["conversation-config"])

# The one entity class whose exposure this router's dial reaches, as an id prefix. Named for
# the CLASS rather than the word "secret" alone: ruff's S105 reads a constant called `_SECRET`
# holding a literal as a hardcoded credential.
_CLASS_PREFIX = "secret:"


class ClearBody(BaseModel):
    # forbid unknown keys, like every other config body here: a silently-dropped stray reads
    # as "cleared" while the tombstone is still in the file.
    model_config = ConfigDict(extra="forbid")

    entity: str


class ExposureBody(BaseModel):
    """One central-store secret's exposure for this conversation. `name` is a STORE NAME, never
    an entity id — the id is built server-side, which is what locks the write to `secret:`.
    `expose` carries the dial's three states: true/false write the row, None deletes it
    (undecided — asked on first use).
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    expose: bool | None = None


def _raw_grants(conv_dir: Path) -> dict:
    """The `grants:` mapping as routine.yaml literally carries it — never the parsed config.

    What the operator must be able to remove is the row that is THERE, including one a rename
    or a hand edit left in a spelling the validator would drop: a row dropped at load time is
    invisible to the engine but still in the file, and still the thing a later reader sees.
    """
    raw = read_yaml(conv_dir / "routine.yaml", {})
    grants = raw.get("grants") if isinstance(raw, dict) else None
    return dict(grants) if isinstance(grants, dict) else {}


def _held(conv_dir: Path) -> list[str]:
    """The allow-forever grants: the TRUE rows, sorted — what this conversation HOLDS.

    `grants:` true rows are legal only where no native routine.yaml switch exists
    (`entities.TRUE_ROW_CLASSES` — `secret:` today), so in practice this is the central-store
    exposure a Decisions `allow_forever` wrote (`grants_apply.apply_forever`). Rows are read AS
    STORED rather than filtered by class: a row of any other class is either a hand edit or a
    class a later version added, and in both cases it is a grant the engine honours, so the
    operator has to be able to SEE it. Filtering it out is how the conversation side got here.
    """
    return sorted(k for k, v in _raw_grants(conv_dir).items() if v is True)


def _declined(conv_dir: Path) -> list[str]:
    """The deny-forever tombstones: the FALSE rows, sorted. A true row is an allow-forever
    grant and is not this surface's business.

    `secret:` rows are INCLUDED here, unlike the routine page's `declinedIds` — which leaves
    them out because that page also carries a *Secret exposure* dial able to return a withheld
    name to "ask on first use". A conversation has no such dial (its own-secrets card is the
    private `secrets.d` store, a different thing), so excluding them would reproduce exactly
    this finding's defect for the secret class: `exposure.secret_state` reads a
    `secret:NAME: false` row as denied, and nothing would ever clear it.
    """
    return sorted(k for k, v in _raw_grants(conv_dir).items() if v is False)


def _stored_key(grants: dict, entity: str, *, value: bool = False) -> str | None:
    """The key this request names, as the file spells it — or None when there is no such row
    with `value`. The canonical form is tried too, so a request naming `fs-read:~/x` reaches
    the expanded row a Decisions click wrote.

    `value` is what makes one matcher serve both halves of the mapping: False is a deny
    tombstone (cleared to loosen), True an allow-forever grant (cleared to withdraw). Matching
    on the value is what keeps each route unable to do the other's job — neither can touch a
    row of the other sign, so neither surface can be turned into the other by a crafted body.
    """
    wanted = [entity]
    parsed = parse_entity(entity)
    if parsed is not None:
        wanted.append(f"{parsed[0]}:{parsed[1]}")
    for key in wanted:
        if grants.get(key) is value:
            return key
    return None


def _clear_row(info, entity: str, *, value: bool) -> dict:
    """Delete ONE `grants:` row of sign `value` from this conversation's routine.yaml and
    report what the mapping says afterwards — the body both clear routes answer with.

    One writer for both signs: the read-modify-write, the 404 and the live-run signal are the
    same act whichever row is going, and a second copy of it would be the kind of drift this
    campaign exists to remove.
    """
    path = info.cfg.dir / "routine.yaml"
    raw = read_yaml(path, {})
    if not isinstance(raw, dict):
        raise HTTPException(500, f"{path}: expected a mapping at top level")
    grants = _raw_grants(info.cfg.dir)
    key = _stored_key(grants, entity, value=value)
    if key is None:
        kind = "declined-access" if value is False else "held-grant"
        raise HTTPException(404, f"{info.slug} has no {kind} row for {entity!r}")
    del grants[key]
    raw["grants"] = grants
    atomic_write_yaml(path, raw)
    live = signal_config_change(info, ["grants"], {"grants": grants})
    return {"ok": True, "cleared": key, **({"told_live_run": True} if live else {})}


def _exposure(conv_dir: Path) -> dict[str, bool]:
    """This conversation's SHARED-store exposure map: `{NAME: bool}` for its `secret:` rows.

    Keyed by the store NAME, not the entity id, because that is what the dial is per — and
    because the names themselves come from `/api/settings/secrets`, which is denied to the
    routine token (`app.ROUTINE_TOKEN_DENIED_READS`) and must not be mirrored here. This reader
    answers with the rows this conversation carries and nothing about the store.
    """
    return {k[len(_CLASS_PREFIX):]: v for k, v in _raw_grants(conv_dir).items()
            if k.startswith(_CLASS_PREFIX) and isinstance(v, bool)}


def _secret_entity(name: str) -> str:
    """`secret:<NAME>` for a valid central-store name, or 400.

    The entity id is BUILT here from a store name rather than accepted from the body, which is
    what locks this route to the `secret:` class: `parse_entity` rejects anything that is not a
    bare environment-variable name (`entities.KEY_RE`), so a body naming `util:signal` or
    `fs-read:~/x` cannot reach a row of that class, and the two clears' sign lock stays the only
    way to touch one. `secret:` is also the one class whose TRUE row is legal at all
    (`entities.TRUE_ROW_CLASSES`, `normalize_grants`), so no other class could be exposed here
    even if it were reachable.
    """
    parsed = parse_entity(f"{_CLASS_PREFIX}{name}")
    if parsed is None:
        raise HTTPException(400, f"{name!r} is not a central-store secret name "
                                 f"(letters, digits and underscores, not starting with a digit)")
    return f"{parsed[0]}:{parsed[1]}"


@router.get("/conversations/{slug}/secret-exposure")
def read_exposure(request: Request, slug: str) -> dict:
    """Which of the SHARED store's secrets this conversation's util calls may receive.

    The rows only — the store's names are the settings endpoint's business. An absent name is
    UNDECIDED: the engine asks the operator the first time a util call declares it (D39).
    """
    info = conversation_info(request, slug)
    return {"slug": info.slug, "exposure": _exposure(info.cfg.dir)}


@router.put("/conversations/{slug}/secret-exposure")
def set_exposure(request: Request, slug: str, body: ExposureBody) -> dict:
    """Set ONE secret's exposure for this conversation: expose, withhold, or back to undecided.

    The gap this closes (D216 part a): the two clear routes above can only remove a row that
    already EXISTS, so the exposure decision for a conversation was reachable only by the engine
    asking at first use — while a routine's settings page has carried the three-state dial since
    D103 (`static/views/routine-config-access.js`). `expose: null` deletes the row, because
    undecided IS the absence of one.

    Still ONE named row per write, for this module's standing reason: this panel has no draft and
    no accept, so a wholesale `grants` replace would drop a row that arrived in between. And the
    row written is exactly the row a Decisions `allow_forever` writes
    (`grants_apply.apply_forever` → `config.routine.record_grants`), so the engine honours both
    identically (`engine/asks/exposure.secret_state`).

    What this write can do is bounded by its key, not by its caller: it reads and writes
    `secret:<NAME>` and nothing else. It is operator-only like every write here
    (`app.ROUTINE_TOKEN_MUTATIONS` is empty) — a run exposing a secret to itself is the one
    thing this surface must never permit.
    """
    info = conversation_info(request, slug)
    entity = _secret_entity(body.name.strip())
    path = info.cfg.dir / "routine.yaml"
    raw = read_yaml(path, {})
    if not isinstance(raw, dict):
        raise HTTPException(500, f"{path}: expected a mapping at top level")
    grants = _raw_grants(info.cfg.dir)
    if body.expose is None:
        grants.pop(entity, None)
    else:
        grants[entity] = bool(body.expose)
    raw["grants"] = grants
    atomic_write_yaml(path, raw)
    live = signal_config_change(info, ["grants"], {"grants": grants})
    return {"ok": True, "entity": entity, "exposure": _exposure(info.cfg.dir),
            **({"told_live_run": True} if live else {})}


@router.get("/conversations/{slug}/declined")
def list_declined(request: Request, slug: str) -> dict:
    """This conversation's deny-forever tombstones — what it no longer asks for."""
    info = conversation_info(request, slug)
    return {"slug": info.slug, "declined": _declined(info.cfg.dir)}


@router.post("/conversations/{slug}/declined/clear")
def clear_declined(request: Request, slug: str, body: ClearBody) -> dict:
    """Remove ONE tombstone: the entity returns to undecided (requestable again).

    404 when the conversation has no such declined row — including when the row exists as an
    ALLOW grant, so this route can never be used to take a grant away. `grants` is classified
    LIVE (`configflow.CLASSIFICATION`: the policy is rebuilt and the action schema
    re-projected), so a reply already in flight is TOLD, the same way every other conversation
    config write tells it (F337).
    """
    info = conversation_info(request, slug)
    out = _clear_row(info, body.entity.strip(), value=False)
    return {**out, "declined": _declined(info.cfg.dir)}


@router.get("/conversations/{slug}/grants")
def list_held(request: Request, slug: str) -> dict:
    """The allow-forever grants this conversation HOLDS — what it has been given.

    The deny half of this mapping has had a surface since F783; the allow half had none, on
    either side of the console, so a `secret:NAME: true` row a Decisions click wrote was
    invisible from the moment it landed: the operator could not read what a thread had been
    granted, and could not take it back short of hand-editing the file. The engine honours the
    row identically for a routine and for a conversation (`engine/asks/exposure.secret_state`),
    which is what makes the missing surface a parity gap rather than a feature.
    """
    info = conversation_info(request, slug)
    return {"slug": info.slug, "held": _held(info.cfg.dir)}


@router.post("/conversations/{slug}/grants/clear")
def clear_held(request: Request, slug: str, body: ClearBody) -> dict:
    """Withdraw ONE allow-forever grant: the entity returns to undecided (asked on first use).

    The mirror of `clear_declined`, and deliberately the same shape — clear ONE named row, never
    a wholesale replace, because this panel writes on click and cannot re-read the file first.
    Where clearing a tombstone LOOSENS, clearing a grant TIGHTENS: either way the entity lands
    back on the undecided state the engine asks about, which is the only state reachable from
    here. 404 when no such ALLOW row exists — including when the row is a DENIAL, so this route
    can never be used to lift a denial the operator set (that is `clear_declined`'s job, and it
    is reached by its own press).
    """
    info = conversation_info(request, slug)
    out = _clear_row(info, body.entity.strip(), value=True)
    return {**out, "held": _held(info.cfg.dir)}
