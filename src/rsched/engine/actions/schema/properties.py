"""The larger `ACTION_SCHEMA` properties, declared beside the table that splices them in by name
(`actionschema.py`): the side fields `remind`, `remind_feedback` and `background`, ask_user's
batch fields, and create_routine's design fields.

Every description is prompt surface, sent with each request. A description several kinds share
is CLAUSE-LED (`kind1/kind2: …`), because `kindsurface` ships a run only the clauses of the
kinds it may emit; a cap a field enforces is interpolated from the constant that enforces it.
"""

from __future__ import annotations

from rsched.core.actionkinds import BACKGROUNDABLE_KINDS
from rsched.reminders.checks import MAX_DESCRIPTION_CHARS, MAX_REGEX_CHARS

#: The `remind` object — leave yourself (or another routine) a consequence reminder.
REMIND_FIELD = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "op": {"type": "string", "enum": ["add", "revise", "delete", "dead"],
               "description": "add a new reminder, revise one, delete it, or — with "
                              "`target`, as curator — mark a row in ANOTHER routine's "
                              "store dead: it keeps its tally and stops firing"},
        "id": {"type": "string",
               "description": "revise/delete/dead: the reminder's id (rem-…) — exactly as a "
                              "fire names it; anything else is refused"},
        "regex": {"type": "string",
                  "description": "the pattern, matched against what `kind` names — at most "
                                 f"{MAX_REGEX_CHARS} characters. For "
                                 "the default kind (action) that is the CANONICAL "
                                 "one-line rendering of an action: "
                                 "'util:<name> <args…>', 'script:<name> <args…>', "
                                 "'shell: <command>', 'write_file path=<path>', "
                                 "'read_file paths=<a,b>', '<kind> <field>=<value>' — "
                                 "and nothing else: a file's content or an edit's "
                                 "anchor is never part of it. Anchor it to the class "
                                 "of calls that can cause the consequence, e.g. "
                                 '"^util:fs-ops mv "'},
        "kind": {"type": "string",
                 "enum": ["action", "result", "prose", "turn:first", "turn:finish",
                          "turn:question", "turn:answer", "turn:error"],
                 "description": "what the pattern WATCHES (default action). action = "
                                "the canonical action string, tested BEFORE the "
                                "action runs — the only kind that can HOLD it. The "
                                "others watch what has already happened, so they "
                                "cost no turn and ride the observation instead: "
                                "result = the observation that came back (an exit "
                                "code, an error); prose = this turn's own `say`; "
                                "turn:<moment> = that special turn (first, finish, "
                                "question, answer, error)"},
        "description": {"type": "string",
                        "description": "the caution shown when it fires — what the "
                                       "CONSEQUENCE is and what to check, not that "
                                       "care is needed. One or two sentences, at most "
                                       f"{MAX_DESCRIPTION_CHARS} characters. On "
                                       "op=dead/delete with a `target`: the REASON the row "
                                       "is retired, stored and required"},
        "scope": {"type": "string", "enum": ["local", "global"],
                  "description": "local (default) = yours alone; global = the shared "
                                 "library store, for a consequence that would follow "
                                 "for ANY routine making that call"},
        "reach": {"type": "string", "enum": ["universal", "listed"],
                  "description": "global only: universal = held for every routine "
                                 "whose action matches (a consequence any caller "
                                 "meets); listed = held only for routines whose "
                                 "settings list it (a caution for one kind of work)"},
        "target": {"type": "string",
                   "description": "ANOTHER routine's slug. op=add SETS this hook on it: it "
                                  "fires in ITS runs from its next one on, and that routine "
                                  "decides on each fire whether to keep, mute or remove it; "
                                  "you cannot revise it, and a pattern it removed you cannot "
                                  "set again. Use it for a consequence YOU observed that "
                                  "lands on THAT routine's work. op=dead/delete DISPOSES of "
                                  "a row already in its store — the curator's act, needing "
                                  "`reminders: global`, and the one channel that reaches a "
                                  "routine that never runs again"},
    },
    "description": "OPTIONAL, on any action: leave yourself a CONSEQUENCE REMINDER "
                   "the same turn you notice an action had an unintended effect. "
                   "From then on, an action matching `regex` is HELD before it runs "
                   "and you are shown `description` to decide again. `kind` chooses "
                   "what the pattern watches instead: a result, this turn's prose, or "
                   "a special turn — those fire on the observation and never hold. "
                   "Costs no turn "
                   "to write. Also revises or deletes one (op + id) as your own "
                   "tally teaches you which patterns earn their interruptions. With "
                   "`target` it sets the hook on ANOTHER routine, whose runs then meet "
                   "it and whose disposition over it outranks yours — or, as curator, "
                   "retires a row already in that routine's store (`op=dead`).",
}

#: One `remind_feedback` entry — how a hold turned out, the only evidence that tunes a pattern.
_FEEDBACK_ENTRY = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "id": {"type": "string", "description": "the reminder that fired"},
        "label": {"type": "string",
                  "enum": ["could_not", "would_have", "did", "didnt"],
                  "description": "could_not = the consequence was impossible for that "
                                 "action (the pattern is too broad) · would_have = it was on "
                                 "track and you avoided it · did = you went ahead and it "
                                 "happened · didnt = you went ahead and nothing happened"},
        "disposition": {"type": "string", "enum": ["keep", "mute", "remove"],
                        "description": "only for a hook ANOTHER routine set on you (the fire "
                                       "says who), and your say outranks it: keep (leave it "
                                       "live), mute (silence it for the rest of THIS run; its "
                                       "owner still sees it), remove (delete it, and its owner "
                                       "cannot set that pattern on you again)"},
    },
}

#: The field: one entry, or a LIST of them when several reminders fired on the same turn, since
#: every fire wants its own label. ONE schema accepting both types, never a `oneOf` over two:
#: `properties` constrains only an object, so each shape is still held and the entry's prose is
#: emitted once. It carries no `items` bounds either: the reminder grammar judges every entry of
#: a list as it judges a lone object and refuses a repeated id, which no keyword can express.
REMIND_FEEDBACK_FIELD = {
    **_FEEDBACK_ENTRY,
    "type": ["object", "array"],
    "description": "OPTIONAL, on any action: label how a reminder's HOLD turned out — one "
                   "{id, label}, or a LIST of them when SEVERAL fired on one turn (each fire "
                   "wants its own). Costs no turn and is the only evidence that tunes the "
                   "pattern: carry it as soon as you know.",
}

#: The `background` flag — defer ONE call and get the turn back at once. Its description is the
#: only place a run learns what may be deferred, so the led clause is built from
#: `BACKGROUNDABLE_KINDS`. The universal (unled) clause comes FIRST: it is kept for
#: every kind, so a run holding only read kinds still learns there is no cap on calls in
#: flight, and an unled clause after a led one would read as that kind's own prose.
BACKGROUND_FIELD = {
    "type": "boolean",
    "description": ""
                   "run THIS ONE call in the BACKGROUND and get the turn back at once. The "
                   "observation you receive names a handle and says the call is running; the "
                   "REAL observation is appended at a later turn boundary, tagged with that "
                   "handle. Use it for a call that would make a waiting human sit — a heavy "
                   "fetch, a slow test run — and keep working or keep talking "
                   "meanwhile. Do not background a call whose result your VERY NEXT action "
                   "needs — you would only have to wait for it anyway. There is no cap on how "
                   "many may be in flight at once; your own turn budget is the limit, since "
                   "every result still has to be read. A kind that STEERS the run (finish, "
                   "ask_user, report, child, wait, kill) may not defer, nor may any "
                   "write — each refusal says why · "
                   + "/".join(BACKGROUNDABLE_KINDS) + ":"
                   " a READ or a FETCH, whose only effect is the observation it brings back. A "
                   "backgrounded `shell` or `util` CAN write, and declares no target, so "
                   "ordering what it writes stays yours",
}

#: ask_user's batch: several decisions for the user in ONE action — N records sharing a batch
#: id, one turn instead of N. Not a waiting mode: `mode: "blocking"` keeps its meaning. Every
#: per-question sub-field is declared on the ITEM, because `additionalProperties: False` strips
#: an undeclared one SILENTLY; the ask grammar refuses what does not belong.
QUESTIONS_FIELD = {
    "type": "array", "maxItems": 16,
    "items": {"type": "object", "additionalProperties": False, "properties": {
        "question": {"type": "string", "description": "what to decide"},
        "options": {"type": "array", "items": {"type": "string"}},
        # ask_user's per-question fields mean what the same-named top-level field means;
        # declared here only so they are not stripped.
        "default": {"type": "string"},
        "request": {"type": "string"},
        "config_patch": {"type": "object"},
        "blocks_work": {"type": "boolean"},
        "proof": {"type": "object"},
        "supersedes": {"type": "array", "items": {"type": "string"}}}},
    "description": "ask_user: SEVERAL questions in ONE action, each entry carrying for "
                   "itself what a single ask carries — one decision record each, sharing "
                   "a batch id. Not a waiting mode: a batch is filed and you carry on",
}

#: `supersedes`' ask_user clause, appended to the description of the report field it shares.
SUPERSEDES_ASK = (" · ask_user: OPTIONAL — open decision qids this question REPLACES, yours or "
                  "another routine's you found wrong. Yours are withdrawn now; another's when "
                  "the user accepts yours. Never ask them to decline a card")

#: The CLASS claim — the run's own override of what the subject already decided.
BLOCKS_WORK_FIELD = {
    "type": "boolean",
    "description": "ask_user: OPTIONAL — this question is BLOCKING: without this answer the "
                   "run cannot do the work it was fired to do. It overrides the class the "
                   "subject sets (an access `request` blocking, a plain question closing). NOT "
                   "`mode`, which makes your process WAIT — marking a question blocking "
                   "suspends nothing",
}

#: What would show each option's answer was CARRIED OUT. Only the one predicate the engine
#: checks itself is named, because a run choosing one reads this and nothing else.
PROOF_FIELD = {
    "type": "object",
    "description": "ask_user: OPTIONAL, ALL options or none — what shows each answer was "
                   'CARRIED OUT: {"<option>": {"predicate": "<id>", "reads": "<what>", '
                   '"category": "routine_act|operator_act"}}. Partial, or missing a field, is '
                   "REFUSED. Open until one holds; `config_patch_live` is checked for you, "
                   "other ids yours to show",
}

#: The create_routine-only properties, spliced into `ACTION_SCHEMA` with `**` at one position.
#: Their ORDER is part of the always-on contract: `docs/prompt-anatomy.md` quotes the rendered
#: schema byte for byte, so a reordering here is a doc change.
ROUTINE_FIELDS: dict[str, dict] = {
    "pattern": {"type": "string",
                "description": "create_routine: the SETTINGS pattern the new routine "
                               "follows (default: the one that fits its workflow)"},
    "setup": {"type": "array", "items": {"type": "string"}, "maxItems": 12,
              "description": "create_routine: the user's answers to the settings "
                             "pattern's questions — which folders, which mailbox and "
                             "senders, which cadence — one per entry, in their words. They "
                             "become the new routine's proposed settings, which the user "
                             "accepts on its page; they never go into the instruction"},
    "done_when": {"type": "array", "items": {"type": "string"}, "maxItems": 8,
                  "description": "create_routine: what ONE finished run of the new routine "
                                 "leaves behind, in the USER's own words, one per entry "
                                 '("the digest is published and the link works"): lines of '
                                 "its `## Done when`, accounted for at every finish. Carry "
                                 "their answer verbatim; never invent one"},
    "finish_line": {"type": "array", "items": {"type": "string"}, "maxItems": 6,
                    "description": "create_routine: when the ROUTINE is done for good, one "
                                   "outcome per entry led by its judge — `run: …` (a run "
                                   "proves it), `you: …` (only the user decides), "
                                   "`YYYY-MM-DD: …` — plus `until YYYY-MM-DD`. Most "
                                   "routines never end (a monitor, a digest): omit it then"},
    "never": {"type": "array", "items": {"type": "string"}, "maxItems": 8,
              "description": "create_routine: what a run of the new routine must NEVER "
                             'do, in the USER\'s words, one per entry ("never mail the '
                             'funder"): lines of its `## Never`, and its settings leave off '
                             "what would allow it. Omit it when they named none"},
    "produces": {"type": "array", "items": {"type": "string"}, "maxItems": 7,
                 "description": "create_routine (required): what the routine exists to "
                                "PRODUCE, in the user's words — `principal: <who>` once, "
                                "then per measure `<id> · <count|level> · <higher|lower> — "
                                "<what it counts>`; its own scripts/outcome.py counts them"},
    "carry_notes": {"type": "array", "items": {"type": "string"}, "maxItems": 8,
                    "description": "create_routine: MEMORY NOTES of yours to copy into the new "
                                   "routine, by topic — nothing else you know carries, so a "
                                   "recipe telling it to read one is false on its first run "
                                   "unless it is named here. Name only what its task needs"},
    "confirm": {"type": "string",
                "description": "create_routine: the draft's CONFIRM TOKEN, returned by the "
                               "preview as `confirm_token` — the materializing call presents "
                               "it, and it counts only once the USER's own answer carries it, "
                               "so put it in the approving option of the go-ahead ask_user"},
    "revises": {"type": "boolean",
                "description": "create_routine: REVISE the EXISTING routine `target` names "
                               "instead of creating one (recipe-authoring) — `prompt` is the "
                               "revision, one line per change. It is one decision for the "
                               "operator; once approved ITS next run makes the edit, never "
                               "you"},
}
