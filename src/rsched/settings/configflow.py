"""Config changed while a run is LIVE, and the vocabulary of every surface a `config_patch`
may address.

`CLASSIFICATION` declares for EVERY patch field whether a live run adopts it at its next turn
boundary (`LIVE`) or keeps what it booted with (`NEXT_RUN`), with the reason the run is shown
(`change_note`); `tests/engine/loop/test_configflow.py` fails on a field of either patch model it
lacks. The four `*_PATCH_FIELDS` sets are what a filed `config_patch` is judged against: the two
routine-shaped ones ARE their request models' fields, the other two fail-closed allow-lists.
"""

from __future__ import annotations

from .patchmodels import ConversationPatch, RoutinePatch

LIVE = "live"
NEXT_RUN = "next_run"

#: Every PATCH field → (half, why). The `why` is what the live run reads in its note, so it
#: says what the run actually does with the field.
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
    # The escalation ladder is read at every turn boundary, which makes it LOOK live — but from
    # the config object composed at boot, so an edit mid-run never reaches the run already going.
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
    "screen_claims": (NEXT_RUN, ("the check on a finish's claims reads the config composed at "
                                 "boot, so a run already going is checked as it started")),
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

#: The LIVE fields: the only ones whose VALUE is worth shipping to a running engine.
ADOPTABLE = tuple(f for f, (half, _) in CLASSIFICATION.items() if half == LIVE)

#: The vocabulary of each routine-shaped surface — the fields of the request model its PATCH
#: route takes. A filed `config_patch` is judged against the ONE surface its apply will patch,
#: never their union: a routine proposal naming a conversation-only field would otherwise file
#: clean and be refused on the operator's click.
ROUTINE_PATCH_FIELDS = frozenset(RoutinePatch.model_fields)
CONVERSATION_PATCH_FIELDS = frozenset(ConversationPatch.model_fields)

#: The routing key that names the instance's own `config.yaml` inside a `config_patch`
#: (`{"server": {...}}`). A patch carries this key OR routine fields, never both: one patch is
#: applied by one route, and a mixed body would half-land.
SERVER_KEY = "server"

#: The instance fields a patch may name — an ALLOW-LIST of fields that already have a validated
#: runtime writer, and fail-closed by being one: the auth tokens, the bind address, the homes
#: and the catalogs are sealed by absence, and so is any field `ServerConfig` gains later.
#: `tests/engine/loop/test_configflow.py` pins the set to the apply route's `ServerPatch` model.
SERVER_PATCH_FIELDS = frozenset({
    # the runtime knobs
    "sandbox", "max_concurrent_runs", "registry_rescan_s", "github_client_id",
    "browser_view_url", "desktop_broker_url", "desktop_view_url",
    # the single-name pointers INTO the catalogs — the pointer is patchable, the catalog is not
    "system_model", "system_effort", "compaction_model", "compaction_effort",
    "decision_model", "decision_media_model",
    # the fleet-wide defaults for the tool_call and uncensored roles, pointers the same way
    "system_tool_call_model", "system_tool_call_effort",
    "system_uncensored_model", "system_uncensored_effort",
})

#: The routing key that names ONE EXISTING row of the model catalog
#: (`{"model_row": {"name": <row>, <field>: <value>}}`). `model_row`, not `model`: the routine
#: surface's own `models` key binds roles to catalog names, and two keys one letter apart would
#: address different surfaces unnoticed.
MODEL_ROW_KEY = "model_row"

#: The fields of that row a patch may name. A MODEL row carries no credentials (an endpoint
#: does, and stays operator-only), so its leaves may be proposed — but not `name` or `model`,
#: which identify the row, nor `fallbacks`, a routing chain: changing one of those replaces the
#: model rather than adjusting it. Creation and deletion stay operator-only too.
#: `tests/engine/loop/test_configflow.py` pins the set to the apply route's body model.
MODEL_ROW_PATCH_FIELDS = frozenset({
    "endpoint", "context_tokens", "temperature", "max_tokens",
    "multimodal", "audio", "video",
})


def classify(fields: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Split the PATCH's fields into (live, next_run, unknown), preserving order. `unknown` is
    returned rather than swallowed, so an undeclared field reads as UNKNOWN to the run instead
    of silently as "next run".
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
    Every field is named, not just the adopted ones: the run must be told which ones wait.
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
