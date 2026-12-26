"""`partial` is for a blocker the run cannot remove, never for a shortfall of its own, and every
surface a run reads says so in the same words: the harness, the finish bullet, the schema, the
documentation and the seeded library (D204)."""

import re

import tree_index
from helpers import run_context
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.schema.kindprose import KIND_PROSE
from rsched.engine.prompt.harness import harness_contract

REPO = tree_index.ROOT
DOC = (REPO / "docs" / "prompt-anatomy.md").read_text(encoding="utf-8")
SEED = REPO / "library-seed"

#: Definitions that call a run's own shortfall `partial`. Narrow on purpose: the `job` action's
#: `blocked` outcome says "waits on something outside your reach", which is a blocker.
RETIRED = ("could do is done", "outside your reach stopped feasible")

#: What `partial` means, in the engine's own words: one phrase per surface.
BLOCKER_HARNESS = "`partial` is for a blocker you cannot remove"
BLOCKER_BULLET = "ONLY when something you cannot unblock yourself stopped work"
BLOCKER_SCHEMA = "only when something you cannot unblock yourself stopped work"

#: What an `ok` finish may be made to wait for: only what the run's own actions reach. An outside
#: act or a filed request is no `partial` (the reach half), and a request never makes skipped work,
#: a failed check or an unapplied change done (the honesty half). The harness and the schema's
#: `status` description say it; the finish bullet must not, since the wire already carries it.
REACH_HALF = ("actions reach",)
HONESTY_HALF = ("never stands in for",)


def _finish_bullet() -> str:
    return next(prose for covers, prose in KIND_PROSE if "finish" in covers)


def _status_description() -> str:
    return ACTION_SCHEMA["properties"]["status"]["description"]


def _paragraph(text: str, needle: str) -> str:
    for para in text.split("\n\n"):
        if needle in para:
            return para
    raise AssertionError(f"no paragraph carries {needle!r}")


def test_the_harness_paragraph_never_pairs_a_known_flaw_with_partial(make_routine):
    """The honesty paragraph asks for the flaw and then says what the status is NOT for."""
    d = make_routine(slug="d204")
    contract = harness_contract(run_context(d, "20261023-130002"),
                               kinds=["read_file", "finish"])
    para = _paragraph(contract, "Name the flaw that would change what a reader concludes")
    assert "an honest `partial` beats an overclaimed `ok`" not in para, (
        "the harness honesty paragraph still tells a run that an honest `partial` beats an "
        "overclaimed `ok` — a run with a flaw of its own to name reads that as the status to "
        "pick (D204)"
    )
    assert BLOCKER_HARNESS in para, (
        "the harness honesty paragraph no longer says what `partial` is for — it must name a "
        "blocker the run cannot remove, so naming a flaw of its own stays an `ok` finish"
    )
    # the honest-response sentences around it stay
    assert "Be honest in your response." in para
    assert "Name the flaw that would change what a reader concludes" in para


def test_the_finish_bullet_does_not_define_ok_as_everything_the_run_could_do(make_routine):
    """`ok` is the default ending, including one with a named shortfall of the run's own."""
    bullet = _finish_bullet()
    for retired in RETIRED:
        assert retired not in bullet, (
            f"the finish bullet still defines the status with {retired!r} — a run that skipped "
            "a step or could not get a check green reads itself as not ok (D204)"
        )
    assert BLOCKER_BULLET in bullet, (
        "the finish bullet no longer restricts `partial` to a blocker the run cannot remove"
    )
    assert "failed (the job could not be done)" in bullet, "the `failed` leg was lost"
    # the bullet is projected per run; it must still reach a finish-only routine
    d = make_routine(slug="d204b")
    contract = harness_contract(run_context(d, "20261023-130002"), kinds=["finish"])
    assert BLOCKER_BULLET in contract


def test_the_schema_status_description_says_partial_means_blocked():
    """The model validates its reply against this description, so one that contradicts the bullet
    tells a run both."""
    desc = _status_description()
    for retired in RETIRED:
        assert retired not in desc, (
            f"ACTION_SCHEMA's `status` description still carries {retired!r} (D204)"
        )
    assert BLOCKER_SCHEMA in desc, (
        "ACTION_SCHEMA's `status` description no longer restricts `partial` to a blocker the "
        "run cannot unblock itself"
    )
    assert "failed = the job could not be done" in desc


def test_every_status_surface_says_an_ok_finish_waits_on_nothing_outside_the_run(make_routine):
    """An `ok` finish's conditions are the run's own."""
    bullet, desc = _finish_bullet(), _status_description()
    contract = harness_contract(run_context(make_routine(slug="r3566"), "20261118-140002"),
                                kinds=["read_file", "finish"])
    for needle in REACH_HALF:
        for surface, text in (("the schema description", desc),
                              ("the harness contract", contract)):
            assert needle in text, (
                f"{surface} does not say that an `ok` finish's conditions are ones the run's "
                f"own actions reach ({needle!r} missing) — a run with a request pending reads "
                "itself as partial"
            )
    for needle in HONESTY_HALF:
        assert needle in contract, (
            f"the harness lost the honesty half ({needle!r}): without it the same clause reads "
            "as permission to file a request instead of doing reachable work"
        )
    # …and the BULLET must NOT restate it: the wire carries the schema description on every
    # turn, so a copy there is prompt weight
    assert REACH_HALF[0] not in bullet, (
        "the finish bullet restates what the enforced wire already carries — cut it rather "
        "than rewording it (tests/engine/actions/schema/test_kind_prose.py holds this bound)")
    # the harness paragraph is unconditional, so a finish-only routine reads it too
    assert REACH_HALF[0] in harness_contract(
        run_context(make_routine(slug="r3566b"), "20261118-140002"), kinds=["finish"])


def test_no_engine_prose_defines_the_status_by_the_run_s_reach():
    """Neither definition is anywhere in the package or the seed library."""
    roots = [REPO / "src" / "rsched", SEED]
    hits: list[str] = []
    for root in roots:
        for path in sorted(root.rglob("*.py")) + sorted(root.rglob("*.md")):
            # join `\`-continued prose lines first, or a needle spanning the wrap matches nothing
            raw = re.sub(r"\\\n\s*", "", path.read_text(encoding="utf-8"))
            text = " ".join(raw.split())
            hits += [f"{path.relative_to(REPO)}: {retired!r}"
                     for retired in RETIRED if retired in text]
    assert not hits, (
        "the retired definitions of `partial` are still in the tree:\n" + "\n".join(hits)
    )


def test_the_doc_quotes_the_engine_s_status_prose():
    """docs/prompt-anatomy.md quotes all three engine surfaces, and the Help tab shows it as the
    prompt."""
    assert "an honest `partial` beats an overclaimed `ok`" not in DOC, (
        "docs/prompt-anatomy.md still quotes the retired closing clause of the honesty "
        "paragraph — §4's explanation and §5.1's fence both carry it"
    )
    for needle in (BLOCKER_HARNESS, BLOCKER_BULLET, BLOCKER_SCHEMA):
        assert needle in DOC, f"docs/prompt-anatomy.md does not carry the new prose {needle!r}"
    for retired in RETIRED:
        assert retired not in DOC, (
            f"docs/prompt-anatomy.md still quotes {retired!r} as the status definition"
        )


def test_the_seed_general_task_calls_no_skipped_step_of_its_own_partial():
    """A skipped step is an `ok` finish with the shortfall named, and the seed asks no run to write
    a ledger, which is the engine's."""
    text = (SEED / "workflows" / "general-task.py").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    assert "ledger entry is `partial`" not in flat, (
        "the general-task seed calls a run that skipped a step of its own `partial` — that is "
        "an `ok` finish with the shortfall named (D204)"
    )
    assert "LEDGER entry" not in flat, "the run's ledger is the engine's to write"


def test_the_seed_converse_does_not_call_a_mid_plan_handover_partial():
    """A conversation that hands back mid-plan has done what it could; the goals stay open."""
    flat = " ".join((SEED / "workflows" / "converse.py").read_text(encoding="utf-8").split())
    # the clause, not the words "mid-plan": the pattern names that handover as an ordinary `ok`
    assert "partial when the job is not done" not in flat, (
        "the converse seed still calls a mid-plan handover `partial` — a non-final reply is an "
        "`ok` finish with the goals left open (D204)"
    )
    assert "reserve partial for something you cannot unblock yourself" in flat, (
        "the converse seed no longer says what partial IS for, so a reply with work left over "
        "has nothing to read but the old habit"
    )
    assert "Status ok" in flat, "the converse seed no longer states the reply's status"


def test_the_seed_rule_carries_the_engine_s_definition():
    """A new installation reads the definition in this rule, so it must agree with the engine."""
    flat = " ".join((SEED / "rules" / "evidence-discipline.md")
                    .read_text(encoding="utf-8").split())
    assert "`partial` only when something you cannot unblock yourself stopped work" in flat, (
        "the seeded evidence-discipline rule still defines the status by the run's reach"
    )
    assert "A shortfall of your own is never a blocker" in flat
    assert re.search(r"a step you skipped,.*work you chose to leave", flat), (
        "the seeded rule no longer lists what counts as a shortfall of the run's own"
    )
