"""What a release owes, checked on every commit: a version whose release notes are in the same
tree and in order, entries short enough to read, and no one-shot migration past the day it said
it would be deleted — announced ahead, so the red does not land on whoever ships that day."""

from __future__ import annotations

import itertools
import re
import warnings
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

import rsched
from rsched.core import migration_markers as markers
from tree_index import ROOT, SRC

#: Beside the gate's own evidence, already the place a verdict's detail is looked up.
MIGRATION_WARN_FILE = ROOT / ".audit-wt" / ".gate-evidence" / "migration-warn-window.txt"
#: The writing standard's bound on a release entry, and the first release it binds.
CHANGELOG_ENTRY_MAX, CHANGELOG_BOUNDED_FROM = 40, (0, 574, 0)


def _changelog() -> str:
    return (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_version_bump_has_changelog_entry():
    headers = re.findall(r"^## \[(\d+\.\d+\.\d+)\] — (\d{4}-\d{2}-\d{2})$",
                         _changelog(), flags=re.MULTILINE)
    assert headers, "CHANGELOG.md has no '## [x.y.z] — YYYY-MM-DD' release header"
    assert headers[0][0] == rsched.__version__, (
        f"__version__ is {rsched.__version__} but the newest CHANGELOG.md header is "
        f"[{headers[0][0]}] — every version bump ships its release notes in the same commit")


def test_changelog_versions_never_repeat_or_go_backwards():
    """Several writers release into one main, and a merge that keeps its own entry on top passes
    the check above while main has already shipped the same number."""
    versions = [tuple(int(n) for n in v.split("."))
                for v in re.findall(r"^## \[(\d+\.\d+\.\d+)\]", _changelog(), flags=re.MULTILINE)]
    bad = [f"{'.'.join(map(str, a))} above {'.'.join(map(str, b))}"
           for a, b in itertools.pairwise(versions) if a <= b]
    assert not bad, f"CHANGELOG.md headers repeat or go backwards: {bad[:5]}"


def test_changelog_entries_stay_short():
    entries = re.split(r"^## \[(\d+)\.(\d+)\.(\d+)\][^\n]*$", _changelog(),
                       flags=re.MULTILINE)[1:]
    long_ = [f"{'.'.join(v)}: {n} lines" for *v, body in itertools.batched(entries, 4)
             if tuple(map(int, v)) >= CHANGELOG_BOUNDED_FROM
             and (n := len(body.strip("\n").splitlines())) > CHANGELOG_ENTRY_MAX]
    assert not long_, f"CHANGELOG entries over {CHANGELOG_ENTRY_MAX} lines: {long_}"


# ---- migrations --------------------------------------------------------------------------

def _policed() -> list[Path]:
    """The files the policy reads, pinned to THIS checkout, never the installed package's."""
    return markers.policed_paths(repo=ROOT, package=SRC)


def test_migration_code_declares_expiry_and_expires():
    today = datetime.now(tz=UTC).date()
    problems = [
        f"{d.path.relative_to(ROOT)}: migration expired {d.expires} — it has converged "
        "on production; DELETE the migration code (the delete-after-convergence "
        "policy, see CLAUDE.md)"
        for d in markers.expired(today, _policed())]
    problems += [
        f"{path.relative_to(ROOT)}: migration-shaped code (or a back-compat alias table) "
        "without a MIGRATION(expires=YYYY-MM-DD) marker — every one-shot migration and every "
        "deprecation must declare when it is overdue for deletion. A comment that merely "
        "MENTIONS a marker does not declare one (rsched.core.migration_markers.declares)"
        for path in markers.undeclared(_policed())]
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("text", [
    '"""One-shot boot migration onto ONE off switch — MIGRATION(expires=2026-11-15).',
    "    # MIGRATION(expires=2026-11-15): `schedule.disabled` folded into one off switch",
    "(MIGRATION(expires=2026-11-15)): the seed sync only ADDS missing patterns",
    "MIGRATION(expires=2026-10-20)",
    "# MIGRATION(expires=2026-11-15) — ONE-SHOT: move an existing install off root",
    ("    # (A fresh install gets the revision from the seed sync above.)\n"
     "    # MIGRATION(expires=2026-12-31): the fourteen INSTALLED patterns gain"),
    "    sync_seed_utils(server.libraries_home)\n    # MIGRATION(expires=2027-01-31): the gu",
])
def test_a_marker_that_opens_its_sentence_declares(text):
    hit = markers.MARKER.search(text)
    assert hit and markers.declares(text, hit.start())


@pytest.mark.parametrize("text", [
    "    # their MIGRATION(expires=2026-10-15) came due and the drain is complete",
    ('    """The three `trigger_*` appliers were deleted when their '
     "MIGRATION(expires=2026-10-15)\n    came due; the routes that queued them went too"),
    "# the deprecation whose MIGRATION(expires=2026-10-15) we honoured in 0.423.1",
    ("    # (The `converse` pattern's goals revision was carried by a one-shot here until its\n"
     "    # MIGRATION(expires=2026-11-30) was honoured: it ran on 2026-10-08"),
])
def test_a_marker_a_sentence_mentions_declares_nothing(text):
    """A tombstone comment that spells the marker it describes would otherwise turn main red on
    its date over code that no longer exists; a wrapped sentence opens a line and is still one."""
    hit = markers.MARKER.search(text)
    assert hit and not markers.declares(text, hit.start())


def test_a_narrated_marker_cannot_excuse_a_real_migration(tmp_path):
    """Otherwise mentioning a marker in prose would buy silence forever."""
    shaped = tmp_path / "migrate_thing.py"
    shaped.write_text('"""Its MIGRATION(expires=2027-01-01) was honoured long ago."""\n\n'
                      "def run_migration(server):\n    return {}\n", encoding="utf-8")
    assert markers.undeclared([shaped]) == [shaped]
    assert markers.declarations([shaped]) == []
    shaped.write_text("# MIGRATION(expires=2027-01-01): the real thing\n"
                      "def run_migration(server):\n    return {}\n", encoding="utf-8")
    assert not markers.undeclared([shaped])
    assert [d.expires for d in markers.declarations([shaped])] == ["2027-01-01"]


def test_a_back_compat_alias_table_must_declare_an_expiry(tmp_path):
    """A back-compat layer here is an alias table: a constant holding the pre-rename SPELLING. A
    protocol adapter named `*_compat.py` deprecates nothing, so the filename is not the rule."""
    shim = tmp_path / "widget_compat.py"
    shim.write_text('"""What the widget layer was called before the rename."""\n\n'
                    'LEGACY_FILE = "state/widgets.json"\n'
                    'SETTING_KEY, SETTING_ALIAS = "gadgets", "widgets"\n', encoding="utf-8")
    adapter = tmp_path / "vendor_compat.py"
    adapter.write_text('"""A vendor-compatible adapter — deprecates nothing."""\n\n'
                       'ENDPOINT = "https://example.invalid/v1"\n'
                       "def complete(prompt):\n    return prompt\n", encoding="utf-8")
    assert markers.undeclared([shim, adapter, Path(markers.__file__)]) == [shim]


def _announce(due: list[tuple[int, markers.Declared]], destination: Path) -> None:
    """Warn about the markers coming due AND write them down: pytest folds a PASSING test's
    warning into a summary xdist suppresses, so the file is the delivery that is still there
    tomorrow. An empty window removes the file, or a cleared one keeps shouting."""
    if not due:
        destination.unlink(missing_ok=True)
        return
    rows = "\n".join(f"  {d.path}: MIGRATION expires {d.expires} — {left} day(s) left"
                     for left, d in sorted(due))
    notice = (f"{len(due)} MIGRATION marker(s) expire within {markers.WARN_DAYS} days and the "
              f"suite goes RED on the day — delete the converged migration code now, before the "
              f"deadline lands on whoever happens to ship that day:\n{rows}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        f"MIGRATION WARN WINDOW ({markers.WARN_DAYS} days), written "
        f"{datetime.now(tz=UTC).isoformat(timespec='seconds')}\n{notice}\n", encoding="utf-8")
    warnings.warn(notice, UserWarning, stacklevel=1)


@pytest.mark.filterwarnings("default:.*MIGRATION marker:UserWarning")
def test_migrations_expiring_soon_are_announced_before_they_turn_red():
    """The hard expiry above keeps the policy; this only announces and never fails."""
    due = markers.due_soon(datetime.now(tz=UTC).date(), markers.WARN_DAYS, _policed())
    _announce(due, MIGRATION_WARN_FILE)
    assert MIGRATION_WARN_FILE.exists() == bool(due)


def test_the_warn_window_reaches_further_than_the_hard_fail_and_is_delivered(tmp_path):
    """A marker at the far edge of the window is announced, by name and date, on a day the hard
    check still passes; one a day further is not; and an emptied window takes its notice away."""
    today = date(2027, 1, 1)
    edge, beyond = (today + timedelta(days=markers.WARN_DAYS + n) for n in (0, 1))
    marked = {}
    for name, day in (("edge", edge), ("beyond", beyond)):
        marked[name] = tmp_path / f"migrate_{name}.py"
        marked[name].write_text(f"# MIGRATION(expires={day}): the converged shape\n",
                                encoding="utf-8")
    files = list(marked.values())
    assert list(markers.expired(today, files)) == []
    due = markers.due_soon(today, markers.WARN_DAYS, files)
    destination = tmp_path / "evidence" / "window.txt"
    with pytest.warns(UserWarning, match=f"1 MIGRATION marker.*{markers.WARN_DAYS} days"):
        _announce(due, destination)
    written = destination.read_text(encoding="utf-8")
    assert f"migrate_edge.py: MIGRATION expires {edge} — {markers.WARN_DAYS} day(s) left" in written
    assert "beyond" not in written
    _announce([], destination)
    assert not destination.exists()
