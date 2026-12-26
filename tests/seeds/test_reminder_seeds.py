"""The curated reminders the library ships: each holds the command shapes its caution is about and
leaves the neighbours alone. A shipped pattern holds actions in every routine of a fresh install,
so one that fires on harmless turns taxes all of them.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsched.engine.actions import eventmarks, writeform
from rsched.engine.actions.canon import canon
from rsched.reminders import curated, store
from rsched.utils.header import parse_header

SEED = Path(__file__).resolve().parents[2] / "library-seed" / "reminders"
UTILS = Path(__file__).resolve().parents[2] / "util-seed" / "utils"
SHIPPED = {r.id: r for r in curated.load_global(SEED)}


def _shell(command: str) -> dict:
    return {"kind": "shell", "command": command}


def _sync(*args: str) -> dict:
    return {"kind": "util", "name": "git", "args": ["sync", *args]}


PIPED = "uv run pytest tests/a/test_x.py tests/b/test_y.py tests/c/test_z.py -q 2>&1 | tail -3"

#: reminder -> (actions it must hold, neighbours it must leave alone)
CASES: dict[str, tuple[list[dict], list[dict]]] = {
    "rem-shell-holds-no-secret": (
        [_shell("gu mail list --json > state/mail.json"), _shell("cd /srv/x && gu vision a.png"),
         _shell("for h in a b; do gu remote run $h uptime; done")],
        [_shell("gu doc-read report.pdf | head"), _shell("gu dir-tree ."), _shell("gu git log ."),
         _shell("gu list"), _shell("gu mail-export x"), _shell("grep mail notes.md"),
         {"kind": "util", "name": "mail", "args": ["list"]}]),
    "rem-wait-for-one-child": (
        [{"kind": "wait", "n": 2}],
        # a bare wait returns at the first exit or landing, whichever child it is
        [{"kind": "wait"}, {"kind": "children"}, _shell("wait 1234")]),
    "rem-pgrep-is-missing": (
        [_shell("if pgrep -f worker.py; then echo up; else nohup python worker.py & fi"),
         _shell("ls && pgrep -af daemon")],
        [_shell("grep -l worker /proc/[0-9]*/cmdline"), _shell("pkill -f worker.py")]),
    "rem-pytest-selection-in-a-pipe": (
        [_shell(PIPED), _shell(PIPED.replace("tail -3", "grep passed"))],
        [_shell("uv run pytest tests/a/test_x.py -q | tail -3"), _shell("uv run pytest -q"),
         _shell("wc -l tests/a.py tests/b.py tests/c.py | tail -1")]),
    "rem-git-sync-commits-everything": (
        [_sync("/srv/app"), _sync("/srv/app-main"), _sync("/srv/app", "--no-pull")],
        [_sync("/srv/app", "-m", "Fix the parser"), _sync("/srv/app", "--message", "Fix it"),
         _sync("/srv/app", "--no-push"), _sync("/srv/app", "--continue"),
         _sync("/srv/app", "--abort-rebase"),
         {"kind": "util", "name": "git", "args": ["log", "/srv"]}]),
    "rem-git-stash-is-shared": (
        [_shell("git stash pop"), _shell("cd /srv/x && git stash apply --index")],
        [_shell("git stash pop stash@{1}"), _shell("git stash list"), _shell("git stash push -m x")]),
    "rem-backtick-in-a-commit-message": (
        [_shell('git commit -m "Fix `parse` handling"'), _shell('git commit -am "Drop `old`"'),
         _shell('git add a.py && git commit -q -m "One line\n\nand `code` below"'),
         _shell('git commit -m "Say \\"`word`\\""'),
         _shell('git commit -m "$(cat <<MSG\nFix `parse`\nMSG\n)"')],
        [_shell("git commit -m 'Fix `parse` handling'"), _shell('git commit -m "Fix parse"'),
         _shell('git commit -m "Fix \\`parse\\`"'),
         _shell("git commit -F - <<'MSG'\nFix `parse` handling\nMSG"),
         # a quoted heredoc is literal inside a command substitution too
         _shell("git commit -m \"$(cat <<'MSG'\nFix `parse`\nMSG\n)\"")]),
    "rem-memory-write-replaces-the-note": (
        [{"kind": "memory_write", "name": "tides", "content": "all of it"}],
        [{"kind": "memory_write", "name": "tides", "anchor": "a", "replacement": "b"},
         {"kind": "memory_write", "name": "tides", "delete": True},
         {"kind": "memory_read", "name": "tides"},
         {"kind": "write_file", "path": "notes.md", "content": "x"}]),
}


def test_every_shipped_reminder_has_its_cases():
    assert sorted(CASES) == sorted(SHIPPED) == sorted(p.stem for p in SEED.glob("*.json"))


@pytest.mark.parametrize("rid", sorted(CASES))
def test_a_shipped_reminder_holds_what_it_is_about_and_no_neighbour(rid):
    held, left = CASES[rid]
    reminder = SHIPPED[rid]
    assert reminder.holds
    assert [canon(a) for a in held if not reminder.matches(canon(a))] == []
    assert [canon(a) for a in left if reminder.matches(canon(a))] == []


@pytest.mark.parametrize("rid", sorted(CASES))
def test_one_held_shape_is_met_by_one_shipped_reminder(rid):
    for action in CASES[rid][0]:
        assert [r.id for r in store.matching(list(SHIPPED.values()), canon(action))] == [rid]


@pytest.mark.parametrize("path", sorted(SEED.glob("*.json")), ids=lambda p: p.stem)
def test_a_shipped_reminder_is_stored_as_the_curated_store_writes_it(path, tmp_path):
    written = curated.write_global(tmp_path, SHIPPED[path.stem])
    assert path.read_text(encoding="utf-8") == written.read_text(encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8"))["reach"] == "universal"


def test_creating_a_memory_note_is_not_held():
    create = eventmarks.mark({"kind": "memory_write", "name": "new", "content": "x"},
                             **{writeform.CREATES_KEY: True})
    assert canon(create).endswith("mode=create")
    assert not SHIPPED["rem-memory-write-replaces-the-note"].matches(canon(create))


def test_the_secret_reminder_names_every_seeded_util_that_needs_one_and_no_other():
    """A seeded util that gains or loses a required secret changes what the caution is true of."""
    headers = {p.parent.name: parse_header(p.read_text(encoding="utf-8"))
               for p in sorted(UTILS.glob("*/main.py"))}
    needs = {name: bool(set(h["secrets"]) - set(h["optional_secrets"]))
             for name, h in headers.items()}
    held = {name: SHIPPED["rem-shell-holds-no-secret"].matches(f"shell: gu {name} x")
            for name in needs}
    assert any(needs.values())
    assert held == needs
