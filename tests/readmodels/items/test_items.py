"""The Items read model (`readmodels/items/index.py`) and its API: the merge of the item records,
changelog.jsonl, decisions-answered.json and the report ledger into one indexed shape
(docs/items.md), and the GET /api/items filters. Rows and header are the hook stream's since
F945 step 4, so a fixture writing `report.json` observes it too.
"""

from __future__ import annotations

import json

import pytest

from helpers import seed_report, seed_reports
from rsched.core import memo
from rsched.readmodels.items import changelog, facets, index

REPORT = {
    "schema": 1, "run_id": "self-audit:20260725-000002",
    "generated": "2026-07-25T00:38:00+00:00",
    "since": {"commit": "5854843551", "window": "1 routine run"},
    "summary": "F1 carried; D1 awaits you.",
    "findings": [
        {"id": "F1", "severity": "problem", "title": "A finding with no status on disk",
         "detail": "Blocked on D1.", "evidence": ["src/rsched/engine/loop/loop.py"]},
        {"id": "F2", "severity": "info", "title": "A finding the routine marked open",
         "status": "open", "detail": "still there"},
    ],
    "decisions": [
        {"id": "D1", "title": "Pick a path", "detail": "See F1.",
         "options": ["do it", "leave it"], "status": "open"},
        {"id": "D2", "title": "Already decided", "detail": "done",
         "status": "settled", "resolution": "did it"},
        {"id": "D3", "title": "Answered by the user", "detail": "-", "options": ["a", "b"]},
    ],
}

# The real file mixes pretty-printed and compact objects — a line-oriented parser drops the
# multi-line rows entirely, which is why read_changelog streams with raw_decode.
CHANGELOG = """{"ts": "2026-07-20T10:00:00+00:00", "commit": "aaaa1111", "run_id": "self-audit:1", \
"summary": "0.90.0 \\u2014 F9 fixed the thing"}
{
  "ts": "2026-07-21T10:00:00+00:00",
  "commit": "bbbb2222",
  "run_id": "self-audit:2",
  "title": "pretty-printed row",
  "summary": "0.91.0 \\u2014 D9 settled, F9 revisited"
}
{"ts": "2026-07-22T10:00:00+00:00", "commit": "cccc3333", "run_id": "self-audit:3", \
"items": ["F1", "R2"], "summary": "0.92.0 \\u2014 explicit item links"}
{"ts": "2026-07-23T10:00:00+00:00", "commit": "dddd4444", "run_id": "self-audit:4", \
"summary": "0.93.0 \\u2014 a change naming no item at all"}
"""

BUGS = [
    {"id": "R1", "ts": "2026-07-19T21:20:06+02:00", "routine": "routine-improver",
     "run_id": "routine-improver:20260719-190013", "title": "write_file clobbered a file",
     "detail": "append:true overwrote"},
    {"id": "R2", "ts": "2026-07-20T08:00:00+02:00", "routine": "self-audit",
     "run_id": "self-audit:20260720-080000", "title": "a bug that got fixed", "detail": ""},
]


@pytest.fixture
def audit_home(tmp_path):
    """A routines home holding a self-audit routine with all four item sources."""
    memo.reset()
    home = tmp_path / "routines"
    audit = home / "self-audit" / "audit"
    audit.mkdir(parents=True)
    seed_report(audit.parent, REPORT)
    (audit / "changelog.jsonl").write_text(CHANGELOG, encoding="utf-8")
    (audit / "decisions-answered.json").write_text(
        json.dumps({"D3": "2026-07-25T09:00:00+00:00"}), encoding="utf-8")
    (home / ".control").mkdir(parents=True, exist_ok=True)
    seed_reports(home, BUGS)
    return home


def _by_id(result):
    return {i["id"]: i for i in result["items"]}


# ---- the mixed-format changelog parse ---------------------------------------------------


def test_read_changelog_parses_mixed_compact_and_pretty_rows(audit_home):
    rows = changelog.read(audit_home / "self-audit" / "audit" / "changelog.jsonl")
    assert [r["commit"] for r in rows] == ["aaaa1111", "bbbb2222", "cccc3333", "dddd4444"]
    assert rows[1]["title"] == "pretty-printed row"       # the multi-line row survived intact


def test_read_changelog_keeps_what_parsed_when_the_tail_is_truncated(tmp_path):
    path = tmp_path / "changelog.jsonl"
    path.write_text('{"ts": "1", "commit": "a"}\n{"ts": "2", "comm', encoding="utf-8")
    assert [r["commit"] for r in changelog.read(path)] == ["a"]


def test_read_changelog_missing_file_is_empty(tmp_path):
    assert changelog.read(tmp_path / "nope.jsonl") == []


# ---- status ------------------------------------------------------------------------------


def test_absent_status_reads_unknown_and_is_never_parsed_from_prose(audit_home):
    """A finding written before the self-audit routine emitted `status` carries none. The read
    model says `unknown`; it must NOT recover open-vs-fixed from the title (that is exactly
    the tolerant dual-convention code the house rules ban)."""
    items = _by_id(index.build(audit_home / "self-audit", audit_home))
    assert items["F1"]["status"] == "unknown"
    assert items["F2"]["status"] == "open"          # the report's own field wins when present


def test_report_status_outside_the_vocabulary_reads_unknown(audit_home):
    report = json.loads(json.dumps(REPORT))
    report["findings"][0]["status"] = "FIXED-ish"
    seed_report(audit_home / "self-audit", report)
    memo.reset()
    items = _by_id(index.build(audit_home / "self-audit", audit_home))
    assert items["F1"]["status"] == "unknown"


def test_answered_marker_settles_a_decision_without_a_report_status(audit_home):
    items = _by_id(index.build(audit_home / "self-audit", audit_home))
    assert items["D3"]["status"] == "settled"       # decisions-answered.json is a recorded fact
    assert items["D1"]["status"] == "open"          # the report still wins where it speaks
    assert items["D2"]["status"] == "settled"


def test_archive_only_items_are_addressed_and_carry_no_prose(audit_home):
    """An item the current report has moved past survives through the changelog alone: it is
    archive_only, reads `addressed`, and fabricates no title/detail."""
    items = _by_id(index.build(audit_home / "self-audit", audit_home))
    f9 = items["F9"]
    assert (f9["archive_only"], f9["status"], f9["title"], f9["detail"]) == (True, "addressed", "", "")
    assert f9["type"] == "finding" and items["D9"]["type"] == "decision"
    # origin is the EARLIEST linked row — the first trace of it
    assert f9["origin"]["commit"] == "aaaa1111"


# ---- the changelog join ------------------------------------------------------------------


def test_explicit_items_field_is_the_trusted_join(audit_home):
    items = _by_id(index.build(audit_home / "self-audit", audit_home))
    assert [a["link"] for a in items["F1"]["addressed"]] == ["explicit"]
    assert items["F1"]["addressed"][0]["commit"] == "cccc3333"
    # a bug id joins ONLY through the explicit field
    assert [a["commit"] for a in items["R2"]["addressed"]] == ["cccc3333"]
    assert items["R2"]["status"] == "addressed"
    # a filed report with no changelog row and no delivery is OPEN, not unknown: the ledger
    # records that it exists, which is a status, unlike a finding whose report omits one
    assert items["R1"]["status"] == "open" and items["R1"]["addressed"] == []


def test_prose_matches_are_flagged_best_effort_and_newest_first(audit_home):
    items = _by_id(index.build(audit_home / "self-audit", audit_home))
    rows = items["F9"]["addressed"]
    assert [a["commit"] for a in rows] == ["bbbb2222", "aaaa1111"]     # newest first
    assert {a["link"] for a in rows} == {"best-effort"}


def test_a_changelog_row_naming_no_item_links_nothing(audit_home):
    result = index.build(audit_home / "self-audit", audit_home)
    linked = {a["commit"] for i in result["items"] for a in i["addressed"]}
    assert "dddd4444" not in linked


# ---- shape, ordering, counts -------------------------------------------------------------


def test_item_shape_origin_evidence_and_refs(audit_home):
    items = _by_id(index.build(audit_home / "self-audit", audit_home))
    f1 = items["F1"]
    assert f1["type"] == "finding" and f1["severity"] == "problem"
    assert f1["evidence"] == ["src/rsched/engine/loop/loop.py"]
    assert f1["refs"] == ["D1"]                       # "Blocked on D1." — the graph is navigable
    assert f1["origin"] == {"routine": "self-audit", "run_id": "self-audit:20260725-000002",
                            "ts": "2026-07-25T00:38:00+00:00", "commit": "5854843551"}
    r1 = items["R1"]
    assert r1["type"] == "report" and r1["origin"]["routine"] == "routine-improver"
    assert r1["origin"]["run_id"] == "routine-improver:20260719-190013"
    assert items["D1"]["options"] == ["do it", "leave it"]
    assert items["D2"]["resolution"] == "did it"


def test_counts_cover_every_type_and_status(audit_home):
    result = index.build(audit_home / "self-audit", audit_home)
    counted = facets.counts(result["items"])
    assert counted["type"] == {"finding": 3, "decision": 4, "report": 2}
    assert sum(counted["status"].values()) == len(result["items"])


def test_a_hand_trimmed_fold_stamp_reads_as_no_fold_rather_than_a_500(audit_home, monkeypatch):
    """A report row can carry a `superseded` that is not the `{ts, by, to}` the ledger fold
    writes (a hand-trimmed or hand-batched ledger). Three sites already read the stamp through
    `event_stamp`; the carrier walk read it inline, so ONE such row made `/api/items` raise.
    Every site now agrees: it is not a fold, the row is its own thread, and a row folded into
    it reads its status. The hook stream cannot carry such a stamp, so the rows are handed to
    the read model directly — folded from the hand-written file, as they once were served."""
    from rsched.core.paths import read_jsonl
    from rsched.messages.reports.ledger import fold_rows

    monkeypatch.setattr(index, "read_reports", lambda path: fold_rows(read_jsonl(path)))
    with (audit_home / ".control" / "reports.jsonl").open("a", encoding="utf-8") as fh:
        for row in ({"id": "R3", "ts": "2026-07-26T00:00:00+00:00", "routine": "x",
                     "run_id": "x:1", "title": "trimmed", "target": "owner", "superseded": "R1"},
                    {"id": "R4", "ts": "2026-07-26T01:00:00+00:00", "routine": "x",
                     "run_id": "x:2", "title": "settles R3", "settles": ["R3"]},
                    {"id": "R5", "ts": "2026-07-26T02:00:00+00:00", "routine": "x",
                     "run_id": "x:3", "title": "folded into R3"},
                    {"event": "superseded", "id": "R5", "by": "R3", "to": "owner",
                     "ts": "2026-07-26T03:00:00+00:00"}):
            fh.write(json.dumps(row) + "\n")
    items = _by_id(index.build(audit_home / "self-audit", audit_home))
    assert items["R3"]["superseded"] == {} and items["R3"]["status"] == "settled"
    assert items["R5"]["status"] == "settled"           # its carrier's, as for any fold


def test_an_id_past_four_digits_is_still_an_id(audit_home):
    """`ledger.next_id` mints `R<highest+1>` with no ceiling and the ledger is past R2000. The
    id patterns capped the number at four digits, and `\\b` cannot close before a fifth, so from
    R10000 on an id in prose matched NOTHING: no reflink, no changelog link."""
    seed_reports(audit_home, [{"id": "R12345", "ts": "2026-07-26T00:00:00+00:00",
                               "routine": "x", "run_id": "x:1", "title": "five digits",
                               "detail": "follows up R10001 and F12345"}])
    with (audit_home / "self-audit" / "audit" / "changelog.jsonl").open(
            "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": "2026-07-27T10:00:00+00:00", "commit": "eeee5555",
                             "summary": "1.0.0 — D10000 settled"}) + "\n")
    items = _by_id(index.build(audit_home / "self-audit", audit_home))
    assert items["R12345"]["refs"] == ["F12345", "R10001"]
    assert items["D10000"]["archive_only"] and items["D10000"]["addressed"][0]["link"] == \
        "best-effort"


def test_items_are_ordered_newest_origin_first(audit_home):
    result = index.build(audit_home / "self-audit", audit_home)
    stamps = [i["origin"]["ts"] for i in result["items"]]
    assert stamps == sorted(stamps, reverse=True)


def test_items_and_their_history_are_ordered_by_instant_across_a_clock_change(audit_home):
    """02:10+01:00 is forty minutes AFTER 02:30+02:00, and sorts before it as text — in the list,
    and in the `addressed` history whose oldest row dates an archive-only item."""
    before, after = "2026-10-25T02:30:00+02:00", "2026-10-25T02:10:00+01:00"
    seed_reports(audit_home, [
        {"id": "R7", "ts": after, "routine": "x", "run_id": "x:1", "title": "later"},
        {"id": "R8", "ts": before, "routine": "x", "run_id": "x:2", "title": "earlier"}])
    with (audit_home / "self-audit" / "audit" / "changelog.jsonl").open(
            "a", encoding="utf-8") as fh:
        for ts in (before, after):
            fh.write(json.dumps({"ts": ts, "commit": "c", "items": ["F77"]}) + "\n")
    result = index.build(audit_home / "self-audit", audit_home)
    ids = [i["id"] for i in result["items"]]
    assert ids.index("R7") < ids.index("R8")
    f77 = _by_id(result)["F77"]
    assert [a["ts"] for a in f77["addressed"]] == [after, before]
    assert f77["origin"]["ts"] == before


def test_build_is_memoized_until_a_source_changes(audit_home):
    first = index.build(audit_home / "self-audit", audit_home)
    assert len(index.build(audit_home / "self-audit", audit_home)["items"]) == len(first["items"])
    seed_reports(audit_home, [{"id": "R3", "ts": "2026-07-26T00:00:00+00:00",
                               "routine": "x", "run_id": "x:1", "title": "new", "detail": ""}])
    assert len(index.build(audit_home / "self-audit", audit_home)["items"]) == len(first["items"]) + 1


def test_missing_sources_yield_an_empty_index(tmp_path):
    memo.reset()
    assert index.build(tmp_path / "self-audit", tmp_path)["items"] == []


# ---- filters -----------------------------------------------------------------------------


def test_filter_items_by_type_status_routine_and_search(audit_home):
    items = index.build(audit_home / "self-audit", audit_home)["items"]
    assert {i["id"] for i in facets.filter_items(items, type_="report")} == {"R1", "R2"}
    assert {i["id"] for i in facets.filter_items(items, status="open")} == {"F2", "D1", "R1"}
    assert {i["id"] for i in facets.filter_items(items, routine="routine-improver")} == {"R1"}
    assert {i["id"] for i in facets.filter_items(items, search="clobbered")} == {"R1"}
    # an archive-only item has no prose of its own — its changelog summaries are searchable
    assert "F9" in {i["id"] for i in facets.filter_items(items, search="revisited")}
    assert {i["id"] for i in facets.filter_items(items, type_="report", status="open")} \
        == {"R1"}


# ---- the API -----------------------------------------------------------------------------


def test_api_items_merges_and_filters(api_client):
    c, tmp = api_client
    routines = tmp / "routines"
    audit = routines / "self-audit" / "audit"
    audit.mkdir(parents=True)
    seed_report(audit.parent, REPORT)
    (audit / "changelog.jsonl").write_text(CHANGELOG, encoding="utf-8")
    (routines / ".control").mkdir(parents=True, exist_ok=True)
    seed_reports(routines, BUGS)
    memo.reset()

    data = c.get("/api/items").json()
    assert data["exists"] is True
    assert data["counts"]["type"]["report"] == 2
    assert {r["commit"] for r in data["changelog"]} >= {"dddd4444"}

    reports = c.get("/api/items?type=report").json()
    assert {i["id"] for i in reports["items"]} == {"R1", "R2"}
    assert reports["counts"]["type"]["finding"] == 3    # counts stay UNFILTERED
    assert c.get("/api/items?status=open").json()["total"] == 3
    assert {i["id"] for i in c.get("/api/items?search=clobbered").json()["items"]} == {"R1"}
    assert {i["id"] for i in
            c.get("/api/items?routine=routine-improver").json()["items"]} == {"R1"}


def test_api_items_filters_by_the_routine_a_report_is_addressed_to(api_client):
    """`routine` and `target` are the two ENDS of a report and only the first existed."""
    c, tmp = api_client
    routines = tmp / "routines"
    audit = routines / "self-audit" / "audit"
    audit.mkdir(parents=True)
    seed_report(audit.parent, REPORT)
    (audit / "changelog.jsonl").write_text(CHANGELOG, encoding="utf-8")
    (routines / ".control").mkdir(parents=True, exist_ok=True)
    bugs = [*BUGS,
            {"id": "R3", "ts": "2026-07-21T08:00:00+02:00", "routine": "config-optimizer",
             "run_id": "config-optimizer:20260721-080000", "title": "addressed to the hub",
             "detail": "", "target": "steward-hub-maintainer"}]
    seed_reports(routines, bugs)
    memo.reset()

    only = c.get("/api/items?target=steward-hub-maintainer").json()
    assert {i["id"] for i in only["items"]} == {"R3"}
    # the filter is the ADDRESSEE, not the filer — asking by origin gives a different row
    assert {i["id"] for i in
            c.get("/api/items?routine=config-optimizer").json()["items"]} == {"R3"}
    # an item addressed to nobody matches no target query
    assert c.get("/api/items?target=routine-improver").json()["total"] == 0
    # counts stay over the UNFILTERED set, as documented
    assert only["counts"]["type"]["report"] == 3


def test_api_items_does_not_reparse_the_changelog_on_a_warm_request(api_client, monkeypatch):
    """F450: `/api/items` re-parsed the whole changelog file on EVERY request — even a warm
    one whose `build()` was already a memo hit — so under concurrent heavy-run load the
    177 KB parse ran per request on a bounded threadpool. The tail is now memoized on the
    changelog's own stat-fingerprint, so a second request over unchanged sources parses it
    zero times. The counter catches BOTH callers (build's internal parse and the handler
    tail): a cold request is >=1, and only the warm request's zero proves the fix."""
    c, tmp = api_client
    routines = tmp / "routines"
    audit = routines / "self-audit" / "audit"
    audit.mkdir(parents=True)
    seed_report(audit.parent, REPORT)
    (audit / "changelog.jsonl").write_text(CHANGELOG, encoding="utf-8")
    (routines / ".control").mkdir(parents=True, exist_ok=True)
    seed_reports(routines, BUGS)
    memo.reset()

    calls = {"n": 0}
    real = changelog.read

    def counting(path):
        calls["n"] += 1
        return real(path)

    monkeypatch.setattr(changelog, "read", counting)

    assert c.get("/api/items").status_code == 200      # cold: warms build() and the tail memo
    assert calls["n"] >= 1                              # the cold request does parse it
    calls["n"] = 0
    assert c.get("/api/items").status_code == 200      # warm: every source file is unchanged
    assert calls["n"] == 0                             # F450 — the changelog is NOT re-parsed


def test_api_items_without_the_self_audit_routine(api_client):
    """No maintenance record — but the page still answers, because a summary is an item too and
    comes from `registry.scan` rather than from `report.json` (there are no runs here either,
    so the list is empty; tests/readmodels/items/test_summaries.py covers the case where there are)."""
    c, _ = api_client
    assert c.get("/api/items").json() == {
        "exists": False, "routine": "self-audit", "items": [], "total": 0,
        "counts": {"type": {}, "status": {}, "purpose": {},
                   "active": {"worklist": 0, "unread": 0, "folded": 0, "unroutable": 0,
                              "in_transit": 0, "by_owner": {}}}, "report": None,
        "last_run": None, "queued": [], "answered_decisions": []}


def test_filter_items_accepts_a_comma_status_list(audit_home):
    items = index.build(audit_home / "self-audit", audit_home)["items"]
    active = facets.filter_items(items, status="open,in_progress")
    assert {i["id"] for i in active} == {"F2", "D1", "R1"}    # the Items page's default view
    assert {i["id"] for i in facets.filter_items(items, status="open")} \
        == {"F2", "D1", "R1"}                                 # single status unchanged


def test_a_row_that_was_folded_belongs_to_the_carriers_target(audit_home):
    """A triage row routed to its owner is the CARRIER target's now — the Messages card says so
    (`to`, items/reports). Read as untargeted, it would sit back in front of triage:
    the re-routing F492's fold exists to stop."""
    seed_reports(audit_home, [
        {"id": "R3", "ts": "2026-08-05T10:00:00+02:00", "routine": "self-audit",
         "run_id": "self-audit:x", "title": "carrier", "target": "global-utils-review",
         "supersedes": ["R1"]},
        {"id": "R1", "event": "superseded", "ts": "2026-08-05T10:00:00+02:00",
         "by": "R3", "to": "global-utils-review"}])
    card = _by_id(index.build(audit_home / "self-audit", audit_home))["R1"]
    assert card["to"] == "global-utils-review"


def test_two_items_one_changelog_row_names_are_listed_in_a_fixed_order():
    """They share a moment and may share a number, so the index's order is the order the join
    first names them in — which a set would make different in every process."""
    row = {"ts": "2026-07-27T10:00:00+00:00", "items": ["R5", "F5", "D5", "F40", "D7"]}
    assert list(changelog.addressed_by_id([row])) == ["D5", "D7", "F40", "F5", "R5"]
