"""`decision-record`'s memory assist (D260a): the pre-finish predicate that fires when a
routine's notes have outgrown its notebook, what keeps it off a healthy one, and the route by
which its declaration reaches a live instance."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from rsched.engine.assists.assist_memory import INDEX_BOUND, NOTE_BACKLOG
from rsched.engine.assists.assist_predicates import PREDICATES, Situation
from rsched.library.assists import normalize_assists
from rsched.library.seed_sync import sync_seed_rule_assists
from rsched.lint.documents import lint_rule_text

SEED = Path(__file__).resolve().parents[1] / "library-seed" / "rules" / "decision-record.md"
RULE = "decision-record"
ASSIST_ID = "when-notes-outgrow-memory"
PREDICATE = "notes-outgrew-memory"


def _notes(root: Path, lines: int, *, day: str = "20261206") -> None:
    """`lines` stamped note lines, in the shape `notes.append_line` writes them."""
    path = root / "state" / "notes.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"- [{day}-{(i // 60) % 24:02d}{i % 60:02d}00 · turn {i} · — · util x] "
                   f"finding {i}\n" for i in range(1, lines + 1))
    path.write_text("# Notes\n\n" + body, encoding="utf-8")


def _memory(root: Path, notes: int, *, written: str | None = None) -> None:
    """A `.memory/` notebook with `notes` notes and the engine-owned one-line-per-note INDEX."""
    mem = root / ".memory"
    mem.mkdir(parents=True, exist_ok=True)
    (mem / "INDEX.md").write_text(
        "".join(f"- topic-{i}.md: what topic {i} holds\n" for i in range(notes)),
        encoding="utf-8")
    for i in range(notes):
        (mem / f"topic-{i}.md").write_text(f"# topic {i}\n", encoding="utf-8")
    if written is not None:
        # the same local-wall-clock scale the predicate reads a run id back on
        stamp = time.mktime(time.strptime(written, "%Y%m%d-%H%M%S"))
        for path in mem.glob("*.md"):
            os.utime(path, (stamp, stamp))


def _situation(root: Path, *, kinds: tuple[str, ...] = ()) -> Situation:
    records = [{"turn": n, "kind": kind, "brief": "", "say": ""}
               for n, kind in enumerate(kinds, start=1)]
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=root))
    return Situation(loop=SimpleNamespace(ctx=ctx, turn_records=records))


def _check(root: Path, **over) -> bool:
    return PREDICATES[PREDICATE].check(_situation(root, **over))


# ---- the predicate -------------------------------------------------------------------------

def test_it_answers_at_the_pre_finish_moment():
    """"Promote your notes" is actionable only while the run can still act; at a boundary it
    competes with the work in front of the run."""
    assert PREDICATES[PREDICATE].moment == "pre-finish"
    assert PREDICATES[PREDICATE].describes.strip()


def test_a_note_backlog_since_the_last_memory_write_fires(tmp_path):
    """The half of D260 that shipping (b) did not touch: a pointer brings a NOTE back, not a
    note file's unconsolidated lines."""
    _memory(tmp_path, 3, written="20261101-090000")
    _notes(tmp_path, NOTE_BACKLOG, day="20261206")
    assert _check(tmp_path) is True


def test_a_backlog_one_line_short_of_the_threshold_does_not_fire(tmp_path):
    _memory(tmp_path, 3, written="20261101-090000")
    _notes(tmp_path, NOTE_BACKLOG - 1, day="20261206")
    assert _check(tmp_path) is False


def test_note_lines_older_than_the_last_memory_write_are_already_consolidated(tmp_path):
    """The run that promoted them is not nagged about them: a big notes.md is not by itself a
    backlog — 30 of the 32 live routines have one and a zero backlog."""
    _notes(tmp_path, NOTE_BACKLOG * 3, day="20261001")
    _memory(tmp_path, 3, written="20261201-090000")
    assert _check(tmp_path) is False


def test_an_overgrown_memory_index_fires_on_its_own(tmp_path):
    """The second limb: a catalog longer than a run reads needs merging whatever notes.md does."""
    _memory(tmp_path, INDEX_BOUND + 1, written="20261205-090000")
    _notes(tmp_path, 2, day="20261206")
    assert _check(tmp_path) is True
    _memory(tmp_path, INDEX_BOUND, written="20261205-090000")
    assert _check(tmp_path) is False


def test_a_healthy_notebook_never_sees_it(tmp_path):
    """The fleet's median routine: 9 index entries, 100 note lines, nothing unconsolidated."""
    _notes(tmp_path, 100, day="20261001")
    _memory(tmp_path, 9, written="20261201-090000")
    assert _check(tmp_path) is False


def test_a_notebook_with_no_notes_at_all_counts_every_note_line(tmp_path):
    """The worst case the fleet actually holds: 119 note lines and no `.memory/` note. With no
    note to date the backlog against, every stamped line is unconsolidated."""
    _notes(tmp_path, NOTE_BACKLOG, day="20261206")
    (tmp_path / ".memory").mkdir()
    assert _check(tmp_path) is True
    _notes(tmp_path, NOTE_BACKLOG - 1, day="20261206")
    assert _check(tmp_path) is False


def test_a_run_that_already_consolidated_is_left_alone(tmp_path):
    """A run which did the thing the line asks for must not be nagged for it — that is how a
    layer teaches a run to dismiss it."""
    _memory(tmp_path, INDEX_BOUND + 10, written="20261101-090000")
    _notes(tmp_path, NOTE_BACKLOG * 2, day="20261206")
    assert _check(tmp_path) is True
    assert _check(tmp_path, kinds=("read_file", "memory_write", "write_file")) is False


def test_other_actions_do_not_silence_it(tmp_path):
    """Only a `memory_write` consolidates; a note or a file write is what created the backlog."""
    _memory(tmp_path, INDEX_BOUND + 10, written="20261101-090000")
    _notes(tmp_path, 1, day="20261206")
    assert _check(tmp_path, kinds=("write_file", "memory_read", "finish")) is True


def test_missing_stores_are_not_a_fire(tmp_path):
    """A routine with neither store has nothing to promote, and a predicate that guesses is
    worse than one that misses."""
    assert _check(tmp_path) is False


def test_a_run_whose_relative_paths_resolve_in_a_task_workspace_is_read_there(tmp_path):
    """`run_context.work_dir` is where both stores hang — an open task's workspace, not the
    routine dir (engine/jobs/jobops.py)."""
    job = tmp_path / "job"
    _memory(job, INDEX_BOUND + 5, written="20261201-090000")
    _memory(tmp_path, 1, written="20261201-090000")
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=tmp_path), job_dir=job)
    situation = Situation(loop=SimpleNamespace(ctx=ctx, turn_records=[]))
    assert PREDICATES[PREDICATE].check(situation) is True


# ---- the declaration -----------------------------------------------------------------------

def test_the_seed_rule_declares_the_assist_and_it_validates():
    meta = yaml.safe_load(SEED.read_text(encoding="utf-8").split("---")[1])
    got, problems = normalize_assists(meta.get("assists"), rule=RULE)
    assert problems == []
    entry = next(a for a in got if a.id == ASSIST_ID)
    assert entry.moment == "pre-finish" and entry.payload == "remind"
    assert entry.predicate == PREDICATE
    assert lint_rule_text(SEED.read_text(encoding="utf-8"), filename=SEED.name) == []


def test_the_line_says_what_to_do_with_the_stores_and_names_no_tooling():
    """The payload is authored deliberately: promote, merge, date, delete — in the rule's own
    voice, naming no flag and no file beyond the stores themselves."""
    meta = yaml.safe_load(SEED.read_text(encoding="utf-8").split("---")[1])
    line = next(a["line"] for a in meta["assists"] if a["id"] == ASSIST_ID).lower()
    assert "promote" in line and "merge" in line and "date" in line and "delete" in line
    for forbidden in ("--", "notes.md", "index.md", ".memory/"):
        assert forbidden not in line


# ---- reaching a live instance ---------------------------------------------------------------

def _live_copy(tmp_path: Path, text: str) -> Path:
    """A git-backed live library holding `decision-record.md` as `text`."""
    home = tmp_path / "library"
    (home / "rules").mkdir(parents=True)
    (home / "rules" / f"{RULE}.md").write_text(text, encoding="utf-8")
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-qm", "seed"]):
        subprocess.run(["git", *args], cwd=home, check=True)
    return home


def _ids(home: Path) -> list[str]:
    text = (home / "rules" / f"{RULE}.md").read_text(encoding="utf-8")
    return [a["id"] for a in (yaml.safe_load(text.split("---")[1]) or {}).get("assists") or []]


@pytest.fixture
def live_and_seed(tmp_path, monkeypatch):
    """The live instance's situation: the rule exists with NO `assists:` block (the add-only
    file sync will never replace it), and the seed now declares one."""
    seed_text = SEED.read_text(encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / "library-seed" / "rules").mkdir(parents=True)
    (repo / "library-seed" / "rules" / f"{RULE}.md").write_text(seed_text, encoding="utf-8")
    head, rest = seed_text.split("assists:", 1)
    without = head + "tags:" + rest.split("tags:", 1)[1]
    home = _live_copy(tmp_path, without)
    monkeypatch.setattr("rsched.library.seed_sync.repo_root", lambda: repo)
    assert _ids(home) == [], "the live copy under test must start with no declaration"
    return home, tmp_path


def test_the_declaration_reaches_a_live_rule_that_has_no_assists_block(live_and_seed):
    """An unused layer is not a delivery: editing the seed alone changes nothing on a live
    instance, because `seed_sync.sync_seed_library_docs` is add-only at the FILE level. The
    entry-level sync (`sync_seed_rule_assists`, run at every boot from `cli/daemon.py`) is what
    carries it, which is why this needs no one-shot migration of its own."""
    home, routines = live_and_seed
    assert sync_seed_rule_assists(home, routines_home=routines / "routines") == [
        f"rules/{RULE}.md"]
    assert _ids(home) == [ASSIST_ID]
    text = (home / "rules" / f"{RULE}.md").read_text(encoding="utf-8")
    assert f"predicate: {PREDICATE}" in text
    assert lint_rule_text(text, filename=f"{RULE}.md") == []
    assert "# rule: decision-record — keep the reasoning the artefacts cannot carry" in text


def test_an_already_declared_entry_is_never_inserted_twice(tmp_path, monkeypatch):
    """The DEDUPE, isolated. In `test_carrying_the_declaration_is_idempotent` the second pass
    is also stopped by the removal detector — `_removed_ids` sees the id in the history the
    first carry just committed — so that test alone cannot tell the two mechanisms apart (it
    stayed green through a neuter that deleted the dedupe). Here the live library has no git
    history at all, the removal detector finds nothing, and the only thing between a boot and a
    duplicated entry is the comparison against the ids the live rule already declares.
    """
    seed_text = SEED.read_text(encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / "library-seed" / "rules").mkdir(parents=True)
    (repo / "library-seed" / "rules" / f"{RULE}.md").write_text(seed_text, encoding="utf-8")
    home = tmp_path / "library"
    (home / "rules").mkdir(parents=True)
    live = home / "rules" / f"{RULE}.md"
    live.write_text(seed_text, encoding="utf-8")        # already declares it; never in history
    monkeypatch.setattr("rsched.library.seed_sync.repo_root", lambda: repo)
    assert sync_seed_rule_assists(home, routines_home=tmp_path / "routines") == []
    assert live.read_text(encoding="utf-8") == seed_text
    assert _ids(home) == [ASSIST_ID]


def test_carrying_the_declaration_is_idempotent(live_and_seed):
    """Every daemon boot runs it; the second pass must find nothing to do and change no byte."""
    home, routines = live_and_seed
    sync_seed_rule_assists(home, routines_home=routines / "routines")
    after = (home / "rules" / f"{RULE}.md").read_text(encoding="utf-8")
    assert sync_seed_rule_assists(home, routines_home=routines / "routines") == []
    assert (home / "rules" / f"{RULE}.md").read_text(encoding="utf-8") == after
    assert _ids(home) == [ASSIST_ID]
