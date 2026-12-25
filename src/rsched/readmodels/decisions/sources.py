"""What vouches for a cached list of one home's open questions: a fingerprint of every source
that can change the ANSWER, and of nothing else.

Most of those sources are run `status.json` files, which a live run rewrites every turn. Under a
plain stat fingerprint the list would be invalid on almost every request while anything runs, and
the memo's single flight would turn N readers into N serial walks. So those files are READ for
the two fields that matter, and everything else is stat'd.
"""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path

from rsched.core import memo
from rsched.core.paths import read_json
from rsched.messages import questions

#: Per HOME, each run's `status.json` reduced to what can change the answer, vouched for by that
#: file's own stat. Apart per home because each pass prunes the entries of the home it walks.
_STATUS_ANSWER: dict[str, dict[str, tuple[tuple, tuple]]] = {}


def answer_fingerprint(home: Path) -> tuple:
    """The identity of every source of `home`'s open-question list; a warm call is one stat per
    source, never a catalog walk.
    """
    watched, statuses = _sources(home)
    table = _STATUS_ANSWER.setdefault(str(home), {})
    for gone in set(table) - {str(p) for p in statuses}:
        table.pop(gone, None)       # run dirs come and go with retention
    return (memo.fingerprint(watched),
            tuple(memo.stat_memoized(f"decisions:status:{home}", table, str(p),
                                     memo.fingerprint([p]), partial(_status_answer, p))
                  for p in statuses))


def _sources(home: Path) -> tuple[list[Path], list[Path]]:
    """(the paths to stat, the run status files to read) for one home.

    The home dir itself, which a routine dir appearing or vanishing stamps, then `_dir_sources`
    of every subdir and its runs. The listings are memoized on the dir they list, so a warm call
    never walks a directory.
    """
    watched, statuses = [home], []
    for runs, paths in memo.memoized_shared(f"decisions:dirs:{home}", [home],
                                            lambda: _dir_sources(home)):
        watched += paths
        statuses += memo.memoized_shared(f"decisions:runs:{runs}", [runs],
                                         partial(_status_files, runs))
    return watched, statuses


def _dir_sources(home: Path) -> list[tuple[Path, list[Path]]]:
    """(the runs dir, the paths to stat) for every subdir of a home.

    `routine.yaml` is listed whether or not it exists, so one landing after its mkdir is seen.
    The question and inbox DIRS stand for their files: every write there is an atomic rename
    into the dir, which stamps its mtime. Two status rewrites inside one clock tick could not be
    told apart that way, which is why those files are sources of their own.
    """
    if not home.is_dir():
        return []
    return [(d / "runs", [d / "routine.yaml", questions.pending_dir(d), d / "inbox", d / "runs",
                          questions.archive_dir(d)])
            for d in sorted(home.iterdir()) if d.is_dir() and not d.name.startswith(".")]


def _status_files(runs: Path) -> list[Path]:
    if not runs.is_dir():
        return []
    return [r / "status.json" for r in sorted(runs.iterdir()) if r.is_dir()]


def _status_answer(path: Path) -> tuple:
    """The part of a run's `status.json` that can change the open-question list: its `state` and
    its blocking `question`. An unreadable file says nothing, and never raises.
    """
    status = read_json(path)
    if not isinstance(status, dict):
        return ()
    question = status.get("question")
    return (str(status.get("state", "unknown")),
            json.dumps(question, sort_keys=True, default=str)
            if isinstance(question, dict) else None)
