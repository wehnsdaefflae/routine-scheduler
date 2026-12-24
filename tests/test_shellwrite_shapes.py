"""`marks_a_write()` shape pins — the noise cases and the shape that never fired (F730)."""

from __future__ import annotations

import pytest

from rsched.engine.actions.shellwrite import marks_a_write, writing_span

# Commands that must NOT be marked: reads, probes and state-filtering one-liners. Each is either
# a real fleet command of 2026-10-19 or the minimal shape of one.
READS = [
    pytest.param('ls "$d" >/dev/null 2>&1 && echo ok', id="stdout-discarded-probe"),
    pytest.param("ls /tmp 1>/dev/null", id="fd-1-discarded"),
    pytest.param("cat state/x 2>/dev/null; true", id="stderr-discarded"),
    pytest.param("python3 -c \"\nfor r in rows:\n    if r.get('ts','') >= '2026-10-19': t += 1\"",
                 id="inline-python-date-filter"),
    pytest.param('python3 -c "print(1) if a >= b else print(2)"', id="inline-python-ge"),
    pytest.param('python3 -c "def f(x) -> int: return x"', id="inline-python-arrow"),
    pytest.param("python3 -c \"import json; print(json.load(open('f.json')))\"",
                 id="inline-python-read-open"),
    pytest.param("python3 -c \"print(open('f','r').read())\"", id="inline-python-open-mode-r"),
    pytest.param("python3 - <<'PY'\nimport json\nd = json.load(open('f'))\nprint(d)\nPY",
                 id="heredoc-read"),
    pytest.param('grep -n "a > b" file', id="quoted-gt-in-pattern"),
    pytest.param("echo 'x > y'", id="quoted-gt-in-echo"),
    # A `>` against a bare NUMBER is a comparison, a slice bound or a format spec — never a
    # redirect, because a redirect writes a path. `_QUOTED` stops at the newline, so a
    # MULTI-LINE inline program is no quoted span and these reached the shape test as
    # redirects: 15 of 3,268 fleet commands flagged on one, every one a pure read (F983).
    pytest.param("python3 -c \"\nd = json.load(open('f.json'))\nfor v in d:\n"
                 '    if len(v)>4300:\n        print(v)\n"', id="inline-python-gt-number"),
    pytest.param("python3 -c \"\nrows = [r for r in d if r['n']>1]\nprint(rows)\n\"",
                 id="inline-python-gt-slice-bound"),
    pytest.param('python3 -c "print(f\\"{x:>8} {y:>9,}\\")"', id="inline-python-format-spec"),
    pytest.param("git status --short", id="git-read-verb"),
    pytest.param("wc -l main.md", id="wc"),
    # `ln` is Python's commonest loop variable, and `\\bln\\b` read it as the symlink command:
    # 64 of 3,934 fleet commands flagged on this alone (2026-11-10), every one a pure read.
    pytest.param("python3 - <<'PY'\nfor ln in open('f.jsonl'):\n    ln = ln.strip()\n"
                 "    print(ln)\nPY", id="ln-is-a-loop-variable"),
    pytest.param('python3 -c "rows=[json.loads(ln) for ln in open(p) if ln.strip()]"',
                 id="ln-in-a-comprehension"),
    # A write verb inside NARRATION or a search pattern is text, not a command.
    pytest.param('wc -l api.js && echo "=== files I would touch ==="', id="touch-in-prose"),
    pytest.param('grep -n "def rm\\b" src/store.py; echo "=== cli rm impl ==="',
                 id="rm-in-a-grep-pattern"),
    pytest.param("tagfs --store /srv/data rm --help", id="rm-as-a-subcommands-help"),
    # A write verb the inline program never CALLS cannot write: it is a string literal, a grep
    # pattern or a dict key. Each is the minimal shape of a real fleet command whose run then
    # carried its one `ungated_write` row against a turn that only read. A CALLED `str.replace`
    # still flags and is not pinned here: telling it from `Path.replace` needs a parser.
    pytest.param("python3 -c \"print('write-as-the-principal' in r)\"",
                 id="write-verb-inside-a-string-literal"),
    pytest.param("grep -E 'write_recipe|actions:' $r/routine.yaml | head -12",
                 id="write-verb-inside-a-grep-pattern"),
    pytest.param("python3 -c \"import json; print(json.load(open('f.json')).get('dump'))\"",
                 id="write-verb-as-a-dict-key"),
]

# Commands that MUST be marked. The `open`-family cases are the ones the dead anchor dropped.
WRITES = [
    pytest.param("python3 -c \"open('x','w')\"", id="open-mode-w"),
    pytest.param("python3 -c \"open('x','a').write('y')\"", id="open-mode-a"),
    pytest.param("python3 -c \"import os; os.unlink('f')\"", id="unlink"),
    pytest.param("python3 -c \"Path('p').write_text('x')\"", id="write-text"),
    pytest.param("python3 - <<'PY'\nimport json\njson.dump(d, open(p,'w'))\nPY",
                 id="heredoc-json-dump"),
    pytest.param("python3 - <<'PY'\nopen('notes.md','a').write('x')\nPY", id="heredoc-append"),
    pytest.param("perl -e \"open(F, '>out.txt')\"", id="perl-open"),
    pytest.param("echo hi > state/x.txt", id="plain-redirect"),
    pytest.param('echo hi > "state/x"', id="redirect-to-quoted-target"),
    pytest.param("ls /tmp 1>out.txt", id="fd-1-to-file"),
    # The numeric blanking must not reach a target that merely STARTS with digits: the number
    # has to end the token, so a dated or numbered filename is still a redirect (F983).
    pytest.param("echo hi >2026-11-30.log", id="redirect-to-a-dated-name"),
    pytest.param("echo hi >9.json", id="redirect-to-a-digit-leading-name"),
    pytest.param("echo hi > 2026-11-30.log", id="spaced-redirect-to-a-dated-name"),
    pytest.param("cat >> LEDGER.md", id="append-redirect"),
    pytest.param("echo x | tee /tmp/a", id="tee"),
    pytest.param("sed -i s/a/b/ f.txt", id="sed-in-place"),
    pytest.param("git add -A && git commit -m x", id="git-commit"),
    pytest.param("rm -f /srv/videos/tmp/*", id="rm-glob"),
    # Narrowing the bare-command shape to COMMAND POSITION must not lose a write that reaches
    # it through a runner. These three are the forms the fleet really uses, and the first was
    # genuinely lost by this fix's first draft — caught by diffing the new verdicts against
    # the old shape's over 3,934 commands rather than by reading the pattern.
    pytest.param("find $M -name '*.json' -print0 | xargs -0 -r rm -f", id="xargs-rm"),
    pytest.param("cd /srv/x && ls; rm -rf build", id="rm-after-a-semicolon"),
    pytest.param("find . -name '*.pyc' -exec rm -f {} +", id="find-exec-rm"),
    pytest.param("sudo chown mark:mark /srv/x", id="sudo-chown"),
    pytest.param("cp a.json b.json", id="cp-at-the-start"),
    # The guard on requiring the verb to be CALLED: a call spelled with whitespace, or reached
    # through a module, must still flag.
    pytest.param("python3 -c \"import os; os.replace ('a', 'b')\"", id="call-with-a-space"),
    pytest.param("python3 - <<'PY'\nimport pathlib\npathlib.Path('p').write_bytes(b'x')\nPY",
                 id="write-bytes-through-a-module"),
]


@pytest.mark.parametrize("command", READS)
def test_a_read_or_a_probe_is_not_marked(command: str) -> None:
    assert marks_a_write(command) is False, (
        "a marker that fires on reads is one an auditor learns to discount")


@pytest.mark.parametrize("command", WRITES)
def test_a_write_shaped_command_is_marked(command: str) -> None:
    assert marks_a_write(command) is True, "this command writes and no file-action gate saw it"


def test_the_interpreter_clause_is_reachable_at_all() -> None:
    """The regression that hid F730: a clause that can never match is worse than a missing one."""
    command = "python3 -c \"open('x','w')\""
    assert ">" not in command, "no redirect here: only the interpreter clause can match"
    assert marks_a_write(command) is True


def test_a_read_chain_is_not_joined_across_and_into_one_apparent_write() -> None:
    """`&&` ENDS a command, so a shape's scan must not reach past it (measured 2026-11-07)."""
    command = (
        'cd /home/mark/git-repos/routine-scheduler && echo "=== HEAD ===" && '
        'git log --oneline -8 && echo "=== STATUS ===" && git status --porcelain=v1 | head -30'
        ' && echo "=== UNPUSHED ===" && git log --oneline origin/main..HEAD && '
        'echo "=== WORKTREES ===" && git worktree list && echo "=== STASH ===" && '
        'git stash list'
    )
    assert marks_a_write(command) is False


@pytest.mark.parametrize("command", [
    "git stash push -u -m wip",                      # the write this shape exists to catch
    "git worktree list && echo done && git add -- src/x.py",   # a real write AFTER a read
    "cd /tmp && git apply fix.diff && echo ok",       # a write mid-chain, after a `cd`
    'wc -l f && sed -i "s/a/b/" f',                   # the in-place sed, after a read
])
def test_a_real_write_still_flags_wherever_it_sits_in_the_chain(command: str) -> None:
    """The guard on the narrowing: ending a shape's scan at `&` must not let a genuine write
    through just because a read came first. Each subcommand is judged on its own merits."""
    assert marks_a_write(command) is True


@pytest.mark.parametrize(("command", "writes"), [
    ("git stash list", False),           # inspects the stack
    ("git stash show stash@{0}", False),  # ditto — and `stash@{0}` is a REF, not a verb
    ("git stash", True),                 # the bare form STASHES: it writes
    ("git stash push -u -m wip", True),
    ("git stash pop", True),
    ("git stash apply stash@{1}", True),  # a write form carrying a ref still flags
    ("git stash drop stash@{2}", True),   # ditto: the ref guard must not excuse the verb
])
def test_only_the_writing_forms_of_git_stash_are_marked(command: str, writes: bool) -> None:
    """`stash` is the one verb in this shape's set with read-only subcommands of its own, and
    `git stash list` is how a run is supposed to inspect the stack before popping anything —
    so marking it taught exactly the wrong lesson about a command the house rules encourage."""
    assert marks_a_write(command) is writes


def test_a_filtering_sed_beside_a_grep_flag_is_not_a_write() -> None:
    """The same `&&` bug in the in-place-sed shape, and the commonest way to trip it: `\\bsed\\b`
    followed by anything up to ` -i` matched `sed -n …  && grep -i …`, where the `-i` belongs to
    grep. A filtering sed is a read, which is exactly what that shape's comment says."""
    assert marks_a_write("sed -n '1,5p' notes.md && grep -i error log.txt") is False


def test_the_marker_stays_conservative_where_it_cannot_parse() -> None:
    """A bare `>` outside quotes still flags, even when it means "greater than"."""
    assert marks_a_write('python3 -c "\nif a > b:\n    pass"') is True


@pytest.mark.parametrize(("command", "expected"), [
    ("echo hi > state/x.txt", "> state/x.txt"),
    ("python3 -c \"Path('p').write_text('x')\"", "python3 -c \"Path('p').write_text"),
    ("ls -la f && sed -i s/a/b/ f.txt", "sed -i"),
    ("git worktree list && git add -- src/x.py", "git add"),
])
def test_the_span_that_fired_is_what_the_record_names(command: str, expected: str) -> None:
    """A health row carries the command's first 200 characters, so a shape matching further in
    leaves a record that reads like a pure read: three such rows in one window each sent an
    auditor to the transcript to re-derive the match, which is the work the row exists to save.
    """
    assert expected in writing_span(command)


def test_a_command_that_wrote_nothing_has_no_span() -> None:
    """The span is the marker's own reason, so it must be empty exactly when the marker is False
    — a span on an unmarked command would be a second, disagreeing classifier."""
    assert writing_span("git status --short") == ""
    assert marks_a_write("git status --short") is False


@pytest.mark.parametrize("command", READS + WRITES)
def test_the_span_agrees_with_the_marker_on_every_pinned_case(command: str) -> None:
    """One search answers both readers, pinned over the whole corpus above: a span without a
    mark, or a mark without a span, would mean the record names a shape the marker did not use.
    """
    assert bool(writing_span(command)) is marks_a_write(command)


def test_the_span_stays_one_line_and_bounded() -> None:
    """It goes into a health detail line beside the command, so a multi-line heredoc match must
    not turn one row into forty, and a long match must not crowd out the command itself."""
    command = "python3 - <<'PY'\nimport json\n" + "# padding\n" * 90 + "json.dump(d, open(p,'w'))\nPY"
    span = writing_span(command)
    assert marks_a_write(command) is True
    assert "\n" not in span and len(span) <= 120
