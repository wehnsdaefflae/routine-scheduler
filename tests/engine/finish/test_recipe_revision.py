"""What a finish summary says about the run's own recipe, and what becomes of it: a revision is filed
as ONE card for the operator, a verdict of "no change" is recorded and files none, and a summary
that says neither has not answered."""

from __future__ import annotations

import pytest

from helpers import run_context, server_for, transcript_events
from rsched.engine.finish import recipeproposal
from rsched.engine.loop.runtime import run_routine
from rsched.messages import pending
from rsched.permissions.grantpolicy import GrantPolicy
from scripted_endpoint import finish
from scripted_run import TS, probe, scripted_server

MARKER = recipeproposal.MARKER

#: Verdicts that the recipe needs no change, as runs have worded them.
NULLS = [
    "none", "none.", "**none.**", "No change", "nothing to add", "Recipe unchanged",
    "no revisions needed", "N/A",
    # with the reason after it
    ("none — the recipe served this run as written; the shortfall was a missing util"
     " capability (file upload), already reported."),
    "none — the recipe served this run as written; the stages routed correctly.",
    "none — the recipe served this run as written.",
    "none.** The recipe served this run as written — the stage modules routed correctly.",
    ("none needed — `stages/verify-models.md` and `scripts/radar.py` served this run well"
     " once extended; the `probe` verb addition is a durable capability."),
    "Recipe unchanged: nothing this run contradicted.",
    "no change needed; main.md's stages all held.",
    "none - the recipe served this run as written.",
    # scoped to the recipe's own files
    ("none needed in main.md/stages/ — the recipe served as written. (The projektagent.py"
     " script addition is exactly the kind of deterministic sub-step persistence the harness"
     " guidance calls for, done in-run rather than proposed.)"),
    "no change to the recipe — every stage held.",
    "no changes needed in stages/scan.md or main.md.",
    "nothing to change in main.md; the stages routed correctly.",
    "no change needed in main.md/stages/.",
]

#: Revisions, several of which open with a word a null verdict opens with: "the recipe never says
#: X" is the ordinary way to write one, and dropping those loses what matters most.
REVISIONS = [
    "main.md — drop step 4.",
    "main.md — name the ledger before the sweep.",
    "none of the stages name the cursor, so step 2 re-reads it",
    "nothing in stages/scan.md says which feed is authoritative — name it",
    "nothing in stages/scan.md says which feed is authoritative",
    "no change to stages/scan.md except reading the cursor first",
    "stages/scan.md: read the cursor before the feed.",
    "stages/gather-evidence.md — step 4 should fold the health stream, not sample it.",
    "`scripts/radar.py` — none of its probes record the model id; add it.",
    "v1.2 of main.md — drop step 4.",       # a dot inside a name ends no clause
]


def _read(summary: str) -> tuple[list[str], bool, bool]:
    return (recipeproposal.extract(summary), bool(recipeproposal.null_verdict(summary)),
            recipeproposal.answered_the_ask(summary))


@pytest.mark.parametrize("line", NULLS)
def test_a_verdict_of_no_change_is_an_answer_and_no_revision(line):
    assert _read(f"Done.\n{MARKER} {line}") == ([], True, True)


@pytest.mark.parametrize("line", REVISIONS)
def test_a_revision_is_read_whole(line):
    assert _read(f"Done.\n{MARKER} {line}") == ([line], False, True)
    assert _read(f"Done.\n- {MARKER} {line}")[0] == [line]       # inside a list


@pytest.mark.parametrize("summary", [
    "", "Done. Nothing to add.", "Scanned 38 postings. The recipe served this run.",
    f"I thought about a {MARKER.lower()} but did not make one.",
    "The next run should consider a RECIPE REVISION eventually.",
    "I thought about RECIPE REVISION a lot.",
    f"I weighed a {MARKER} main.md, drop step 4, and left it out.",
    f"{MARKER}   ", f"Work done.\n{MARKER}",
])
def test_a_summary_without_a_marked_line_has_not_answered(summary):
    """Prose about a revision is not one, and a bare marker says nothing."""
    assert _read(summary) == ([], False, False)


def test_more_revisions_than_one_card_can_show_are_capped():
    summary = "\n".join(f"{MARKER} change {i}" for i in range(20))
    assert len(recipeproposal.extract(summary)) == recipeproposal.MAX_LINES


# ---- what is filed ---------------------------------------------------------------------------

@pytest.mark.parametrize("spent", [False, True], ids=["authored", "on-the-reserved-turn"])
def test_a_finishing_run_files_its_revision_as_one_card(make_routine, scripted, spent):
    """Filed by the close-out every ending shares, so the finish a spent budget still allows, which
    no gate judges and which is the likeliest to have learned something, files it too."""
    d = make_routine(slug="proposer", budgets={"max_turns": 1 if spent else 20})
    server = scripted_server(d)
    line = ("stages/scan.md — read state/cursor.json before the feed; this run spent two turns "
            "re-deriving it.")
    scripted([probe(), finish(summary=f"Scanned 38 postings.\n{MARKER} {line}")])
    _status, run_dir = run_routine(d, server, run_ts=TS)

    [card] = pending.load_all(server.routines_home)
    assert (card["kind"], card["routine"], card["run_id"]) == (
        recipeproposal.KIND, "proposer", f"proposer:{TS}")
    assert card["fields"]["lines"] == [line]
    assert "proposes a revision to its own recipe" in card["summary"]
    # the run's own result says the card exists, so the next run does not propose it blind
    assert "Recipe revision(s) proposed to the operator" in (run_dir / "result.md").read_text(
        encoding="utf-8")


def _ctx(make_routine, slug="r", **fields):
    d = make_routine(slug=slug)
    return run_context(d, TS, server=server_for(d), **fields)


def _filed(ctx) -> tuple[list[dict], list[dict]]:
    """What the operator's queue and the run's own transcript hold."""
    events = [e["payload"] for e in transcript_events(ctx.run_dir)
              if e["type"] == "stopping_update"] if ctx.transcript.path.exists() else []
    return pending.load_all(ctx.server.routines_home), events


def test_an_answered_ask_is_recorded_and_silence_is_not(make_routine):
    """Without the event a run that judged its recipe sound and one that ignored the ask would
    leave the same record; neither may cost the operator a card."""
    ctx = _ctx(make_routine)
    assert recipeproposal.maybe_propose(ctx, "Scanned 38 postings. All quiet.") == ""
    assert _filed(ctx) == ([], [])
    assert recipeproposal.maybe_propose(ctx, f"Done.\n{MARKER} none — it served.") == ""
    cards, [event] = _filed(ctx)
    assert cards == []
    assert event == {"revisions": recipeproposal.NONE, "recipe_proposal": "",
                     "run_id": ctx.run_id}


def test_the_same_revision_twice_is_one_card_and_a_new_one_is_its_own(make_routine):
    """A routine is asked at EVERY finish, so it notices the same gap again; reasoning that is new
    must not be folded into the standing card and lost."""
    ctx = _ctx(make_routine)
    first = recipeproposal.maybe_propose(ctx, f"{MARKER} main.md — tighten step 2.")
    assert first and recipeproposal.maybe_propose(
        ctx, f"{MARKER} main.md — tighten step 2.") == first
    recipeproposal.maybe_propose(ctx, f"{MARKER} stages/report.md — drop the table.")
    cards, events = _filed(ctx)
    assert len(cards) == 2
    assert events[0]["recipe_proposal"] == first and "revisions" not in events[0]


@pytest.mark.parametrize("why", ["a-child", "a-background-task", "a-run-that-may-edit-it"])
def test_a_run_with_no_recipe_to_propose_for_files_no_card(make_routine, why):
    """A child's task is its parent's brief and a background task is a brief somebody typed; a run
    that may write its recipe makes the edit, and a card would be a second copy of it."""
    fields = {"a-child": {"depth": 1},
              "a-run-that-may-edit-it": {"grants": GrantPolicy(recipe_unlocked=True)}}
    ctx = _ctx(make_routine, **fields.get(why, {}))
    if why == "a-background-task":
        ctx.server.background_home = ctx.routine.dir.parent
    assert recipeproposal.maybe_propose(ctx, f"Done.\n{MARKER} main.md — drop step 4.") == ""
    assert _filed(ctx)[0] == []


def test_a_queue_that_cannot_be_written_costs_the_card_and_not_the_finish(make_routine,
                                                                         monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError("the queue is not writable")

    monkeypatch.setattr(pending, "queue", boom)
    assert recipeproposal.maybe_propose(_ctx(make_routine), f"{MARKER} main.md — x") == ""
