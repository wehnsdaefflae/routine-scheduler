"""What a `create_routine` DRAFT observation says — the design as it will be built, the catalog
the workflow choice is made against, the settings patterns with their questions, the design
checks, and the exact next step.

Nothing here creates anything. Every string is read by the drafting run, which puts the open
points to the user as decisions; `observations.routines` renders the lists into its text.
"""

from __future__ import annotations

from pathlib import Path

from rsched.authoring import outcome_contract
from rsched.config import ServerConfig
from rsched.library.workflows import list_workflows
from rsched.settings import patterns as pattern_store

from . import confirm, draftlint

#: The always-present choice beside the library patterns: draft one FITTED to this task, so the
#: list is never closed. The user picking it is the gate — the only place a pattern is drafted.
GENERATE_SLUG = "generate"

#: Patterns tagged `meta` are HARNESSES (e.g. `converse` assumes a present user), not buildable.
META_TAG = "meta"


def workflow_catalog(server: ServerConfig) -> list[dict]:
    """Every BUILDABLE library pattern, one line each, and `generate` LAST — the real catalog
    the draft's choice is made against. `meta` patterns are excluded.
    """
    return [{"slug": w["slug"], "description": w["description"] or w["name"],
             **({"when_to_use": w["when_to_use"]} if w["when_to_use"] else {})}
            for w in list_workflows(server.libraries_home)
            if META_TAG not in (w.get("tags") or [])] + [
        {"slug": GENERATE_SLUG,
         "description": "draft a NEW pattern fitted to this task, and build the routine on it",
         "when_to_use": "no pattern above fits this task without stretching it"}]


def unknown_workflow(slug: str, workflow: str, catalog: list[dict]) -> dict:
    """The refusal of a design naming a pattern the catalog lacks, before the user is asked to
    confirm anything.
    """
    return {"kind": "create_routine", "slug": slug, "workflow": workflow,
            "rejected": True, "workflow_catalog": catalog,
            "reason": f"no workflow {workflow!r} exists in the library. Put the choice to "
                      "the user as an ask_user whose options are workflow_catalog below."}


def settings_patterns(server: ServerConfig, workflow: str) -> list[dict]:
    """The settings patterns a routine on `workflow` can follow, with the questions each one
    needs answered — what the preview shows so the clarification covers them.
    """
    patterns = pattern_store.list_all(server.libraries_home)
    on_workflow = [p for p in patterns if p["workflow"] == workflow] or patterns
    return [{"slug": p["slug"], "summary": p["summary"], "when": p["when"],
             "asks": [a["question"] for a in p["asks"]]} for p in on_workflow]


#: The design judgements a draft must have made — the operator's standing intake rules. This is
#: their only live copy.
_DESIGN_CHECKS = (
    ("SHAPE — if the task BOTH ingests/processes signal (reads sources, updates state, "
     "computes) AND sends outbound communication (mail, messages, publishing), offer the user "
     "the choice of TWO routines in one LANE instead of one: a lane fires its members in "
     "order, so an outbound-sender member placed last acts on the state the ingesting member "
     "just refreshed instead of waiting a whole cadence. Their call, not yours. "
     "(Operator standing rule.)"),
    ("MECHANISM — judge which parts of the task are judgment-free and repeated identically "
     "every run (fetching/polling, parsing structured data, arithmetic, filtering/sorting/"
     "dedup, threshold checks, assembling a fixed artifact) and say so in the instruction: "
     "those belong in the routine's OWN scripts/, written once and called thereafter, with "
     "the recipe staying the single interpreter. Genuinely generative work — drafting prose, "
     "weighing fit, deciding what matters — stays in the recipe. A capability other routines "
     "would share too is a util, not this routine's script. "
     "(Operator standing rule.)"),
    ("OWNERSHIP — the instruction is the TASK and nothing else. Conduct is general RULES "
     "(one copy each in the library, bound by slug in routine.yaml, read at run time with "
     "read_rule) and capability is user-set PERMISSIONS. Put neither in the instruction, and "
     "never let it assume a rule or permission is present. If the draft mixes conduct into "
     "the task ('message me on discord when…', 'improve your own prompt each run'), do not "
     "copy it in — name it to the user as a rule or permission choice. Conduct baked into "
     "the instruction keeps acting after they change the routine's setup, which takes the "
     "control surface away from them."),
    ("SETTINGS — the routine is saved with its SETTINGS PATTERN's values (settings_patterns "
     "below lists the ones for this workflow, each with the questions it needs answered: "
     "cadence, folders, mailbox, what a run gate should watch). Ask the user every one of "
     "those questions the task does not already answer, as decisions. Carry their "
     "answers in `setup` — never in the instruction, which stays the task alone. A draft "
     "that names a schedule ('every Monday…') is answering one of them: put it in `setup` "
     "and phrase the task per-run ('each run, cover what appeared since the last covered "
     "point, tracked in state/') so it holds whatever the cadence turns out to be."),
)


def _next_step(token: str) -> str:
    """What the drafting run does with the preview: which points go to the user, in which
    field each answer lands, and how the approved draft is confirmed.
    """
    return ("Nothing is created yet. Put this draft to the user as DECISIONS, not as "
            "prose: every point still open goes out as its own `ask_user` carrying "
            "`options`, which the console renders as numbered picks. A question "
            "without options is a blank text box that makes the user compose an "
            "answer you already knew how to offer them. The WORKFLOW question is "
            "always one of these, and its options are the entries of "
            "workflow_catalog — which always ends in 'generate', drafting a new "
            "pattern fitted to this task; never present the workflow as already "
            "chosen. State what the routine PRODUCES each run and what one finished run "
            "leaves behind in the user's own words; if either is YOUR inference, it is "
            "an open point and it goes out as an ask_user with options like the rest. "
            "Their answer about a finished run goes in `done_when`, one outcome per "
            "entry, in their words — it becomes the recipe's Done when, which every run "
            "accounts for. ASK A SECOND, DIFFERENT QUESTION: is there a state after "
            "which this routine is FINISHED for good — a thing submitted, a migration "
            "complete, an event past — and who judges it? Their answer goes in "
            "`finish_line`, each outcome led by its judge (`run:` the run can prove "
            "it, `you:` only they can, `YYYY-MM-DD:` a date reaches it), plus `until "
            "YYYY-MM-DD` for a date after which it stops either way. Many routines "
            "honestly have none (a monitor, a digest) — then omit it, but ASK, because "
            "a routine nobody asked runs forever. ASK A THIRD: is there anything a "
            "run must NEVER do? Each answer goes in `never`, in their words — never "
            "into `done_when`, which lists outcomes. ASK A FOURTH: what does this "
            "routine exist to PRODUCE, for whom, as numbers they would count "
            "(applications sent, interviews, euros won, kilograms) — never activity it "
            f"does to itself. Their answer goes in `produces`: {outcome_contract.FORM}; "
            "nothing is created without it. Pick the settings pattern from "
            "settings_patterns with them and ask each of its questions the task does "
            "not answer; their answers go in `setup`. Then finish the reply — or put "
            "the go-ahead itself to "
            "them as a BLOCKING ask_user, whose answer reaches you without ending the "
            "reply. Once the user has APPROVED it, call create_routine again "
            "with the SAME fields to materialize it; a call with changed fields updates "
            "the draft and restarts the confirmation. "
            + confirm.instruction(token))


def observation(draft: dict, catalog: list[dict], patterns: list[dict], *,
                updated: bool, same_reply: bool = False,
                mem_dir: Path | None = None) -> dict:
    """The preview: what WILL be created, the choice lists, the design checks and the next
    step. `same_reply` marks a confirming call made by the reply that drafted it, held because
    the user has not answered since.

    `mem_dir` is the CREATING run's own notebook, so the lint can say which of the notes this
    draft cites the new routine will not inherit.
    """
    instruction = draft["instruction"]
    token = confirm.token_for(draft)
    obs = {"kind": "create_routine", "slug": draft["slug"], "name": draft["name"],
           "workflow": draft["workflow"], "draft": True, "updated": updated,
           "confirm_token": token,
           "instruction_chars": len(instruction),
           "instruction_preview": instruction[:600],
           "workflow_catalog": catalog,
           "settings_patterns": patterns, **draftlint.preview_keys(draft, mem_dir),
           "design_checks": list(_DESIGN_CHECKS),
           "next": _next_step(token)}
    if same_reply:
        obs["held"] = ("This reply already drafted the routine and the user has not answered "
                       "since. Show the draft and finish the reply — or put the go-ahead to "
                       "them as a BLOCKING ask_user, whose answer arrives in this same reply, "
                       "and confirm once they have given it.")
    return obs


def withheld(draft: dict, why: str) -> dict:
    """The observation for a confirming call that carried no approval of the user's own."""
    return {"kind": "create_routine", "slug": draft["slug"], "draft": True, "held": why,
            "confirm_token": confirm.token_for(draft)}
