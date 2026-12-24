"""Config edited while a run is LIVE — the one table that says what reaches it (F337).

A run reads `routine.yaml` at boot and composes its prompt once. Config edited while it is
running therefore lands on disk with the run unaware of it — except for a handful of fields the
system had grown ad-hoc live paths for (an access-request decision bridges into the live policy
via `engine/asks/requests.py`; the rules picker pushes an added rule through `control.json`). So "I
changed it while it was running" had TWO different meanings depending on which field was
touched, and the run was never told either way.

The fix is not more live paths. It is **one classification, in one place**, plus telling the run:

- `LIVE` — the engine can adopt this at a turn boundary, and does.
- `NEXT_RUN` — it cannot, and says so plainly rather than leaving the operator to guess.

Every field of `RoutinePatch` and `ConversationPatch` must appear in `CLASSIFICATION` below;
`tests/test_configflow.py` fails on a field that does not. That is the whole anti-drift
mechanism: a new config field cannot be added without declaring which half it is in, so the
silent divergence this module exists to end cannot quietly come back. The same test file pins
`ROUTINE_PATCH_FIELDS` / `CONVERSATION_PATCH_FIELDS` to those two models one-to-one — the
vocabulary a decision's `config_patch` is checked against when it is filed.

The delivery seam is the one that already exists for reaching a running run — a signal in the
run's `control.json`, applied at the next turn boundary by `engine/switches.apply_config_change`,
which appends an ENGINE NOTE and records a `user_injection` transcript event. So the change is
IN the conversation the model can see, never a second invisible mutation path.
"""

from __future__ import annotations

LIVE = "live"
NEXT_RUN = "next_run"

#: Every PATCH field → (half, why). The `why` is not decoration: it is what the operator reads
#: in the message, so it must say what the run actually does with the field.
CLASSIFICATION: dict[str, tuple[str, str]] = {
    # ---- adopted at the next turn boundary -------------------------------------------------
    "budgets": (LIVE, "the run's remaining window is re-derived from the new ceilings"),
    "deliberation": (LIVE, "the say contract changes from the next turn"),
    "grants": (LIVE, "the policy is rebuilt and the action schema re-projected"),
    "root_check": (LIVE, "the root command check reads it before the run's next call"),

    # ---- takes effect at the next run ------------------------------------------------------
    "enabled": (NEXT_RUN, "it governs whether the daemon FIRES, not a run already going"),
    "schedule": (NEXT_RUN, "it governs when the next run starts"),
    "run_gate": (NEXT_RUN, "admission is evaluated before the next automatic engine starts"),
    "models": (NEXT_RUN, ("the transport is bound per turn, but swapping a model mid-run is the "
                          "run page's model-switch control, not a config edit")),
    "efforts": (NEXT_RUN, ("the reasoning effort is bound per turn like the model; changing it "
                           "mid-run is the run page's model-switch control, not a config edit")),
    "connections": (NEXT_RUN, "OAuth tokens are injected into the util environment at boot"),
    "machines": (NEXT_RUN, ("the share mounts are made by the daemon at binding time, so they "
                            "reach the NEXT run; an access-REQUEST for `machine:<name>` decided "
                            "mid-run DOES reach this one — `remote` resolves the catalog per "
                            "call from the run's own grant overlay — while a config edit does "
                            "not")),
    "permissions": (NEXT_RUN, ("the held conduct docs are read at boot: their prose is composed "
                               "into the prompt and their capabilities projected into the action "
                               "schema, so widening or narrowing authority reaches the NEXT run; "
                               "an access-REQUEST decided mid-run DOES reach this one — the "
                               "engine folds that one entity into the run's grant overlay and "
                               "re-projects the schema — while this config edit does not")),
    "capabilities": (NEXT_RUN, ("the policy and the action schema are projected from this mapping "
                                "at boot; a live run's schema is already fixed, and its permission "
                                "prose would no longer match what it may do; an access-REQUEST "
                                "decided mid-run DOES reach this one, including `allow_forever` "
                                "— it is recorded in the config AND folded into this run's "
                                "overlay — while this config edit does not")),
    "rules": (NEXT_RUN, ("prose already in the context cannot be unsaid; a conversation's "
                         "/rules picker pushes an ADDED rule to its live run, a config patch "
                         "does not")),
    "fs_read_roots": (NEXT_RUN, ("the sandbox roots are computed at boot and passed to every "
                                 "util subprocess; an access-REQUEST decided mid-run does reach "
                                 "the run, a config edit does not")),
    "fs_write_roots": (NEXT_RUN, ("the sandbox roots are computed at boot and passed to every "
                                  "util subprocess; an access-REQUEST decided mid-run does "
                                  "reach the run, a config edit does not")),
    "keep_runs": (NEXT_RUN, "retention is applied after a run, never during one"),
    "triggers_remove": (NEXT_RUN, ("a trigger is read by the daemon's webhook route when an "
                                   "event arrives, never by a run already going")),
    # The escalation ladder. `engine/ladder.ladder_settings` runs at every turn boundary, which
    # makes it LOOK live — but it reads `ctx.routine`, the config object composed at boot, so a
    # config edit mid-run never reaches the ladder of the run already going. Declaring these
    # LIVE would promise an adoption that does not happen.
    "ladder": (NEXT_RUN, ("whether a run is supervised is read from the config composed at its "
                          "boot, so switching it on reaches the NEXT run; a run already going "
                          "keeps the ladder it started with")),
    "ladder_turn_interval": (NEXT_RUN, ("the turn interval is read from the tuning composed at "
                                        "boot, together with the rung's own turn cap")),
    "oversight_turns": (NEXT_RUN, ("a rung's turn cap is read from the tuning composed at boot; "
                                   "a rung already dispatched keeps the budget it was given")),
    "improve": (NEXT_RUN, "it is read by the improver, not by the run"),
    "chain_actions": (NEXT_RUN, ("a run already going composed its prompt under the old "
                                 "contract: the harness prose tells it whether its actions "
                                 "chain, so the switch reaches the NEXT run")),
    "workflow": (NEXT_RUN, "the recipe was decomposed into the prompt at boot"),
    "pattern": (NEXT_RUN, ("a reference: which library pattern this routine's settings are read "
                           "against — the settings themselves are this routine's own")),
    "shared_reminders": (NEXT_RUN, ("the live reminder set is read once (at boot) and kept in "
                                    "step with the run's own reminder ops")),
    "name": (NEXT_RUN, "a label, not behaviour"),
    "description": (NEXT_RUN, "a label, not behaviour"),
    "tags": (NEXT_RUN, "a label, not behaviour"),
    "title": (NEXT_RUN, "a label, not behaviour"),
    "workdir": (NEXT_RUN, "it is the first write root, computed at boot with the other roots"),
    "outcome": (NEXT_RUN, ("the outcome contract is read when a run ENDS, to measure it; a run "
                           "already going is measured against the contract it booted with")),
}

#: Only these carry a VALUE the engine adopts; the rest of LIVE would be meaningless to ship.
ADOPTABLE = tuple(f for f, (half, _) in CLASSIFICATION.items() if half == LIVE)

#: The PATCH vocabulary of each surface a decision's `config_patch` is applied to — exactly the
#: fields of `RoutinePatch` (`PATCH /api/routines/…`) and of `ConversationPatch`
#: (`PATCH /api/conversations/…`). `settings/config_bridge.py` refuses a key outside the surface the
#: apply will PATCH, on the turn that files the ask. CLASSIFICATION is no substitute: it is the
#: union of both surfaces, so a routine proposal naming `title` passed the filing check and 422d
#: on the operator's click. The engine may not import the web layer, which is why the two sets
#: are spelled out here; `tests/test_configflow.py` pins each one to its model.
ROUTINE_PATCH_FIELDS = frozenset({
    "enabled", "run_gate", "schedule", "budgets", "models", "efforts", "connections",
    "grants", "machines", "root_check", "name", "description", "tags", "pattern", "permissions",
    "capabilities", "rules", "shared_reminders", "improve", "chain_actions", "deliberation",
    "keep_runs", "triggers_remove",
    "fs_read_roots", "fs_write_roots", "outcome",
    # the escalation ladder: its config block, and its two tuning knobs
    "ladder", "ladder_turn_interval", "oversight_turns",
})
CONVERSATION_PATCH_FIELDS = frozenset({
    "title", "tags", "workdir", "budgets", "models", "efforts", "machines", "root_check",
    "connections",
    "deliberation", "fs_read_roots", "fs_write_roots",
    # D216 (d): the escalation ladder reaches a conversation too. The engine never gated it —
    # `engine/ladder.ladder_settings` reads `ctx.routine.ladder` and a conversation IS a
    # RoutineConfig — so only the surfaces were missing.
    "ladder", "ladder_turn_interval", "oversight_turns",
})

#: The THIRD surface: the instance's own `config.yaml`, named by a patch as
#: `{"server": {...}}` (operator, 2026-10-19). Until it existed, a run holding the operator's
#: explicit approval for an instance-wide change had no mechanism at all to land it — two
#: approved changes sat 10 and 3 days in config-optimizer's ledger (R2702), because every
#: `config_patch` was judged against the two ROUTINE-shaped vocabularies above and a server key
#: was refused at filing.
#:
#: FAIL-CLOSED, and that is the whole safety property: this set is an ALLOW-LIST naming only
#: fields that already have a validated runtime writer behind them, so every other
#: `ServerConfig` field — the auth tokens, the bind address, the homes, the source repo, and the
#: endpoint / model / machine / decision CATALOGS — is sealed by not being here, and a field
#: added to `ServerConfig` tomorrow is sealed on the day it lands rather than quietly becoming
#: patchable. `tests/test_configflow.py` pins the set to `ServerPatch` one-to-one and asserts
#: every member is a real `ServerConfig` field, so neither half can drift from the other.
SERVER_PATCH_FIELDS = frozenset({
    # the runtime knobs (`PUT /api/settings/server`)
    "sandbox", "max_concurrent_runs", "registry_rescan_s", "github_client_id",
    "browser_view_url", "desktop_broker_url", "desktop_view_url",
    # the single-name pointers INTO the catalogs — the pointer is patchable, the catalog is not
    # (`PUT /api/settings/system-model`, `/compaction-model`, `/decision-defaults`)
    "system_model", "system_effort", "compaction_model", "compaction_effort",
    "decision_model", "decision_media_model",
    # the fleet-wide default for the TOOL_CALL role (D230) — the cheap half of every routine's
    # work. Patchable for the same reason the system model is: it is a single NAME pointing into
    # the catalog, which the catalog's own CRUD routes still own.
    "system_tool_call_model", "system_tool_call_effort",
    # the fleet-wide default for the UNCENSORED role, a pointer into the catalog the same way
    "system_uncensored_model", "system_uncensored_effort",
})

#: The routing key that names the server surface inside a `config_patch`. A patch carries this
#: key OR routine fields, never both: one patch, one surface, one apply route — a mixed body
#: would need two PATCHes to land, and a half-applied config change is the state the Decisions
#: page must never be in.
SERVER_KEY = "server"

#: The FOURTH surface: ONE EXISTING row of the model catalog, named by a patch as
#: `{"model_row": {"name": <row>, <field>: <value>}}`. The catalogs are sealed from
#: `SERVER_PATCH_FIELDS` above because an entry carries credentials — true of an ENDPOINT
#: (`api_key`, `key_env_file`, `key_var`) and of nothing on a MODEL, which is a pointer at an
#: endpoint plus per-model attributes. So the seal is kept where the reason holds and lifted
#: where it does not: a routine that has MEASURED a symptom down to one row and one leaf can
#: propose that leaf as a card the operator clicks, instead of prose he retypes in Settings.
#:
#: `model_row`, not `model`: the routine surface's own `models` key binds a routine's ROLES to
#: catalog names, and two keys one letter apart would address different surfaces unnoticed.
#:
#: NARROW BY CONSTRUCTION, and each exclusion is a separate decision:
#:   * CREATION and DELETION stay operator-only — this patches a row that already exists;
#:   * `endpoints` stays operator-only, because that is where the key material is;
#:   * `name`, `model` and `fallbacks` are not here: the first two IDENTIFY the row and the
#:     third is a routing chain, so changing one is not adjusting a model but replacing it.
MODEL_ROW_KEY = "model_row"

#: The fields of that row a routine may propose, and nothing else — the operator's words:
#: "one non-credential field of one existing model row (`endpoint`, `context_tokens`,
#: `temperature`, `max_tokens`, the modality bits)". `tests/test_configflow.py` pins this set to
#: the apply route's own body model AND asserts every member is a real `ModelConfig` field.
MODEL_ROW_PATCH_FIELDS = frozenset({
    "endpoint", "context_tokens", "temperature", "max_tokens",
    "multimodal", "audio", "video",
})


def classify(fields: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Split the PATCH's fields into (live, next_run, unknown), preserving order.

    `unknown` should always be empty — the test above guarantees it for declared model fields —
    but it is returned rather than swallowed so an undeclared field reads as UNKNOWN to the run
    instead of silently as "next run", which is the failure mode in miniature.
    """
    live: list[str] = []
    later: list[str] = []
    unknown: list[str] = []
    for f in fields:
        half = CLASSIFICATION.get(f, (None, ""))[0]
        (live if half == LIVE else later if half == NEXT_RUN else unknown).append(f)
    return live, later, unknown


def _render(field: str, values: dict) -> str:
    why = CLASSIFICATION.get(field, ("", "it is not classified — treat it as next-run"))[1]
    val = values.get(field)
    shown = "" if val is None else f" → {val}"
    return f"- {field}{shown}: {why}"


def change_note(fields: list[str], values: dict) -> str:
    """The ENGINE NOTE a live run is given for a config PATCH — what changed, and for each
    field whether it is in effect NOW or at the next run. Empty when nothing was patched.

    Naming every field, not just the adopted ones, is the point: the complaint F337 records is
    not that some fields wait, it is that the run was never told which did.
    """
    live, later, unknown = classify(fields)
    if not (live or later or unknown):
        return ""
    parts = ["the user changed this routine's configuration while you are running."]
    if live:
        parts.append("IN EFFECT NOW, from this turn on:\n"
                     + "\n".join(_render(f, values) for f in live))
    if later:
        parts.append("Saved, but it takes effect at your NEXT RUN — you are still running under "
                     "what you booted with:\n" + "\n".join(_render(f, values) for f in later))
    if unknown:
        parts.append("Changed, but not classified as live or next-run — assume it takes effect "
                     "at your next run: " + ", ".join(unknown))
    return " ".join(parts[:1]) + "\n\n" + "\n\n".join(parts[1:])
