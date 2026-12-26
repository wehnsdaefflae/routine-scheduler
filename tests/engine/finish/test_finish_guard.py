"""Two readings of an authored finish summary: a high-signal action it claims must have been taken by
the run, and one that escaped its own line breaks is repaired. Precision over recall for the first,
since a wrong rejection costs a finished run its ending."""

import pytest

from rsched.engine.finish.actionclaims import unbacked_action_claims
from rsched.engine.finish.closeout import normalize_escaped_newlines

#: A real finish summary claiming a report its run never filed.
CLAIMED = (
    "Steady run — status heartbeat; no watchlist change. Retested one model (MIXED), "
    "escalated the OpenRouter two-key gap to self-audit, and fixed a false-qualification "
    "bug in the test util. OPENROUTER_UTIL_KEY is set (73 chars). Filed report to "
    "self-audit asking them to identify both keys and update model-refusal-test."
)
TWO = "Queued a schedule_run for +3d and posted a report about the failure."


@pytest.mark.parametrize(("summary", "executed", "is_meta", "unbacked"), [
    pytest.param(CLAIMED, {"util", "write_util", "finish"}, False, ["report"], id="claimed"),
    pytest.param(CLAIMED, {"util", "child", "finish"}, True, [], id="a-meta-routine-quotes-it"),
    pytest.param("Raised a report to global-utils-review about the crash.", set(), False,
                 ["report"], id="raised"),
    pytest.param("Filed report to self-audit.", {"report"}, False, [], id="taken"),
    pytest.param(TWO, set(), False, ["report", "schedule_run"], id="two-claims"),
    pytest.param(TWO, {"schedule_run", "report"}, False, [], id="two-taken"),
    pytest.param("No report was warranted; did not file a report this run.", set(), False, [],
                 id="negated"),
    pytest.param("Escalated the issue to the operator and asked them to confirm the keys.",
                 set(), False, [], id="a-paraphrase"),
    pytest.param("The report action is ungated by default; ask_user has a blocking mode.",
                 set(), False, [], id="discussed"),
    pytest.param("Compiled the LaTeX report, verified all 4 pages, and sent the report PDF "
                 "to the user's folder.", set(), False, [], id="a-report-that-is-a-document"),
    pytest.param("Submitted the final report PDF to the journal.", set(), False, [],
                 id="a-document-submitted"),
    pytest.param("Wrote reports/analysis.md, opened three follow-ups, and submitted the final "
                 "build.", set(), False, [], id="a-path"),
    pytest.param("Submitted the reporting schedule for review.", set(), False, [],
                 id="a-derived-noun"),
    pytest.param("Did the work, all green.", {"util"}, False, [], id="no-claim"),
    pytest.param("", set(), False, [], id="empty"),
])
def test_only_a_claim_of_an_action_nobody_took_is_unbacked(summary, executed, is_meta, unbacked):
    assert unbacked_action_claims(summary, executed, is_meta=is_meta) == unbacked


@pytest.mark.parametrize(("summary", "read"), [
    pytest.param("**Done.**\\n\\nShipped the fix.\\nGate green.",
                 "**Done.**\n\nShipped the fix.\nGate green.", id="every-break-escaped"),
    pytest.param("col1\\tcol2\\r\\nval1\\tval2", "col1\tcol2\nval1\tval2", id="tabs-and-crlf"),
    *(pytest.param(kept, kept, id=name) for name, kept in (
        ("a-literal-beside-real-breaks",
         "Line one.\nExplained `print('a\\nb')` renders a break.\nLine three."),
        ("plain", "just one line, no breaks at all"), ("empty", ""))),
])
def test_a_summary_is_unescaped_only_when_every_break_in_it_was(summary, read):
    """With a real newline present a literal one is meant, e.g. in a code snippet."""
    assert normalize_escaped_newlines(summary) == read
