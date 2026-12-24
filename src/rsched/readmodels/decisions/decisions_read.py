"""The Decisions READ model — what is actually open, gathered from three different places.

Split out of `api_questions.py` (F393): the routes are one job, working out what belongs on the
page is another, and the second is where the subtlety lives. An open decision can be a run's
blocking question, a deferred ask, or a self-audit decision awaiting an answer, and each has its
own notion of "already answered" — a snooze, a durable answer record, a message the routine has
since consumed. Getting that wrong shows the operator a question they have already settled.

MEMOIZED per home behind a stat fingerprint of every source that can change the answer
(`_sources`), with the audit report's decisions memoized on their own three inputs. This is
the most-fetched read model in the console — the badge, the tab-open notifier, the activity
feed, the run view and the Decisions page each refetch it on every bus event, once per open
tab — and each call walked all three homes' catalogs from disk (`registry.scan`: every
routine, every run's status.json, a deep copy of every config — 265 ms of Python with warm
registry memos). On 2026-09-14 three runs booting at once put 10-20 copies in flight at
7-25 s each and starved every other request until the settings page would not open. A call
over unchanged sources now costs one stat pass over Path objects built once (milliseconds),
and a burst of identical misses computes once (`memo`'s single-flight).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from rsched.core import memo
from rsched.core.paths import read_json
from rsched.messages import decline, inbox, patchreceipt
from rsched.runs import registry, runindex

from .decisions_ledger import _audit_decisions

#: Settled decisions per routine in the catalog (F525). The archive is durable and grows for
#: the life of the instance; the catalog holds the recent tail, the route sends only the
#: window a reader asks for (`decisions_window`, F810), and the rest stays in `questions/answered/`.
SETTLED_CAP = 25

#: The per-run status file, named once: it is both a fingerprint SOURCE and the one source
#: read for content rather than stat'd (`_answer_fingerprint`).
STATUS_FILE = "status.json"


def _mark_answered(routine_dir, item: dict) -> dict:
    """The single answered-state derivation: an inbox answer file means the user has
    spoken, even while the pending file waits for the next run to consume it. Without
    this, an answered decision re-appears as open on every reload. The answer's source
    rides along so every surface can say WHERE the decision was made (web / discord).
    """
    ans = read_json(routine_dir / "inbox" / f"answer-{item.get('qid')}.json")
    if isinstance(ans, dict) and "text" in ans:
        item["answered"] = True
        item["answer"] = ans["text"]
        item["answer_source"] = ans.get("source", "web")
        # R2778: and WHETHER the patch it carried was applied. Without this the row said
        # nothing at all about a patch-carrying decision, so no reader — the page's own
        # settled branch, or `config-optimizer`, which reads this API rather than the prompt
        # — could tell an applied patch from an answered-but-unapplied one without going to
        # the target's config file.
        if patchreceipt.APPLIED in ans:
            item[patchreceipt.APPLIED] = bool(ans[patchreceipt.APPLIED])
        # And whether the patch was DISMISSED — decided against rather than merely unapplied.
        # Only when it was recorded: absent is the third state (nobody has ruled), and the one
        # the page's unapplied band exists to show, so defaulting it in would empty that band.
        if ans.get(patchreceipt.DISMISSED):
            item[patchreceipt.DISMISSED] = True
        # R2197: and whether the operator DECLINED it. The row says so as a VALUE (`decision`
        # — the same key an access-request decision uses, whose values are all allow_*/deny_*,
        # so there is no collision), because a refusal rendered off its answer TEXT is exactly
        # what the decline verb exists to end. No second boolean: `_archive_answer` already
        # carries `decision` into the durable record a consumed decision is read from, and a
        # flag only one of the two paths set would make a declined card read as an ordinary
        # answer the moment a run consumed it.
        decline.carry(item, ans)
    return item

def _record_dir(server, match: dict):
    """The dir whose inbox/ and questions/pending/ the engine behind a decision actually
    polls — the decision's own routine/conversation/background-task dir.
    """
    if match.get("background"):
        return server.background_home / match["routine"]
    home = server.conversations_home if match.get("conversation") else server.routines_home
    return home / match["routine"]


_HOME_ATTR = {"routine": "routines_home", "conversation": "conversations_home",
              "background": "background_home"}


def _all_questions(server, home_kind: str = "routine") -> list[dict]:
    """Open questions of one home's catalog (`_all_questions_fresh`), reused while nothing in
    the home that can change the answer moved (`_answer_fingerprint` — stat for every source
    but the per-run status files, whose two load-bearing fields are read instead). Callers get
    a copy — `open_decisions` marks snoozes on it and the answer routes look records up in it
    — so the cached list is never touched.
    """
    home: Path = getattr(server, _HOME_ATTR[home_kind])
    sources = _sources(home)
    return memo.memoized_on(f"decisions:{home_kind}:{home}",
                            partial(_answer_fingerprint, home, sources),
                            lambda: _all_questions_fresh(server, home_kind, home))


def file_backed_questions(server) -> list[dict]:
    """Every open FILE-BACKED question, across all three homes. One spelling of the
    three-home loop: a fourth home (or a renamed one) is one edit, not four, and `_HOME_ATTR`
    stays the single enumeration of the kinds.
    """
    return [q for kind in _HOME_ATTR for q in _all_questions(server, kind)]


def find_question(server, qid: str) -> dict | None:
    """The open file-backed record for `qid`, or None. Audit decisions live in the report
    rather than as records (they can be neither snoozed nor deferred), so they are not here.
    """
    return next((q for q in file_backed_questions(server) if q.get("qid") == qid), None)


def _sources(home: Path) -> list[Path]:
    """Every path whose change can alter one home's open-question list — the memo's inputs,
    stat'd BEFORE the walk so a change during it misses next time:

    - the home dir itself (a routine dir created or deleted stamps it) and EVERY subdir's
      `routine.yaml`, present or missing — whether the dir is a routine at all, its slug, a
      background task's `owner`; listed for dirs without one too, so a yaml landing after
      its mkdir is a missing→present transition and not an unseen file;
    - `questions/pending` and `inbox` — a new, rewritten or snoozed record, an answer file:
      every write there is an atomic rename INTO the dir, which stamps the dir's mtime (the
      registry's own `_open_questions_memo` rests on the same fact);
    - `questions/answered` — the durable settled records (F525). Listed for the same reason
      as the other two: a run consuming an answer, or the user revising one, lands a write
      there, and a page still serving the pre-consumption list would show a decision as open
      that has been settled (or miss an amendment the user just made);
    - `runs/` (a run armed, a run pruned) and every run's `status.json` — the live run's
      state and blocking question, the `run_state` a deferred record links back to. The
      FILE, not its dir: an atomic rewrite changes the inode, so no two writes can share a
      fingerprint the way two renames inside one clock tick could share a dir mtime.

    The listings are themselves memoized on the dir they list (home → its subdirs, each
    `runs/` → its status files), so a warm check is one stat per path over Path objects
    built once — ~1 400 stats for 134 dirs and 726 runs — and never a `pathlib` walk.
    """
    subdirs = memo.memoized_shared(f"decisions:dirs:{home}", [home], lambda: _subdirs(home))
    out = [home]
    for d, static in subdirs:
        runs = d / "runs"
        out += static
        out += memo.memoized_shared(f"decisions:runs:{runs}", [runs], partial(_status_files, runs))
    return out


def _subdirs(home: Path) -> list[tuple[Path, list[Path]]]:
    if not home.is_dir():
        return []
    return [(d, [d / "routine.yaml", d / "questions" / "pending", d / "inbox", d / "runs",
                 d / "questions" / "answered"])
            for d in sorted(home.iterdir()) if d.is_dir() and not d.name.startswith(".")]


def _status_files(runs: Path) -> list[Path]:
    if not runs.is_dir():
        return []
    return [r / STATUS_FILE for r in sorted(runs.iterdir()) if r.is_dir()]


#: Per HOME, one run's `status.json` reduced to what can change the ANSWER, keyed by path and
#: validated by that file's own stat — so a pass re-reads only the files that actually moved.
#: Keyed by home because the homes are walked in turn and each prunes its own: one shared table
#: let the second home's pass delete every entry the first had just made.
_STATUS_ANSWER: dict[str, dict[str, tuple[tuple, tuple]]] = {}


def _status_answer(path: Path) -> tuple:
    """The part of one run's `status.json` that can change the open-question list: its `state`
    and its blocking `question`. Everything else the file carries — `turn`, `usage`,
    `elapsed_s`, `updated`, the measure blocks — is rewritten EVERY TURN of a live run and
    cannot add, remove or alter a question. Unreadable (mid-write, truncated by a kill) reads
    as nothing to say, never as a raise into every reader of the page.
    """
    st = read_json(path)
    if not isinstance(st, dict):
        return ()
    q = st.get("question")
    return (str(st.get("state", "unknown")),
            json.dumps(q, sort_keys=True, default=str) if isinstance(q, dict) else None)


def _answer_fingerprint(home: Path, sources: list[Path]) -> tuple:
    """What vouches for a cached question list: the stat fingerprint of every source EXCEPT
    the per-run `status.json` files, plus a content projection of those (`_status_answer`).

    F1049's convoy. Most of a home's sources are run `status.json` files, and a LIVE run
    rewrites its own every turn — so under a plain stat fingerprint the cache was invalid on
    almost every request while anything ran. Each concurrent reader then took the single-flight
    lock in turn, re-stat'd, rejected the leader's entry and recomputed: N readers cost N
    serial computes of ~1.4 s, a cache performing two orders of magnitude worse than none.

    Reading the two fields that matter instead of stat'ing the file keeps every invalidation
    the page depends on (a blocking question appearing or being answered, a run going
    terminal) and drops the ones it does not (a turn's bookkeeping). The projections are
    themselves stat-memoized per file, so a pass re-reads only what moved — a few milliseconds
    warm against the plain stat pass's own few, and well under a tenth of a second cold.
    """
    table = _STATUS_ANSWER.setdefault(str(home), {})
    status = [p for p in sources if p.name == STATUS_FILE]
    live = {str(p) for p in status}
    if len(table) > len(live):
        for gone in [k for k in table if k not in live]:
            table.pop(gone, None)   # run dirs come and go with retention
    return (memo.fingerprint([p for p in sources if p.name != STATUS_FILE]),
            tuple(memo.stat_memoized(f"decisions:status:{home}", table, str(p),
                                     memo.fingerprint([p]), partial(_status_answer, p))
                  for p in status))


def _all_questions_fresh(server, home_kind: str, home: Path) -> list[dict]:
    """Open questions of one home's catalog. Conversation questions carry
    `conversation: True`, detached-task questions `background: True` (+ the owning
    conversation's slug as `owner`), so the answer endpoint and the UI can tell the
    homes apart. Background asks are deferred-only by design — surfacing them here is
    what lets the user see and answer them at all (the answer lands durably in the
    task's inbox).
    """
    marker = {} if home_kind == "routine" else {home_kind: True}
    out: list[dict] = []
    for info in registry.scan(server, home).values():
        seen: set[str] = set()
        active = info.active_run
        if active and active.question:
            seen.add(str(active.question.get("qid")))
            item = {**active.question, "routine": info.slug, "mode": "blocking",
                    "run_id": active.run_id, "run_state": active.state,
                    "asked": active.question.get("asked") or active.ts, **marker}
            if home_kind == "background" and isinstance(info.cfg.owner, dict):
                item["owner"] = str(info.cfg.owner.get("slug") or "")
            out.append(_mark_answered(_record_dir(server, item), item))
        for q in info.open_questions:
            if str(q.get("qid")) in seen:
                continue   # a live blocking question also has a durable pending record
            # a blocking record with no live run behind it (crash/kill) is just deferred now
            mode = "deferred" if q.get("mode") == "blocking" else q.get("mode", "deferred")
            item = {**q, "routine": info.slug, "mode": mode, **marker}
            if home_kind == "background" and isinstance(info.cfg.owner, dict):
                item["owner"] = str(info.cfg.owner.get("slug") or "")
            # a deferred question's `asked` is the run_ts it was filed from — link back to
            # that run (with its live state) when the run dir still exists, so a stale
            # question is recognizable against what its run actually did.
            # ONE run read, by the ts the record carries — not a ts→run map of the whole index,
            # which cost 732 run reads per home for a dozen lookups on this instance (F1049).
            run = runindex.run_at(info.cfg.dir, info.slug, str(q.get("asked") or ""))
            if run:
                item.setdefault("run_id", run.run_id)
                item["run_state"] = run.state
            out.append(_mark_answered(info.cfg.dir, item))
        # F525: decisions a run has ALREADY consumed. Until the durable archive existed,
        # consumption deleted both the pending record and the answer file, so an answered
        # card — and the user's own words in it — vanished at the next boot; the operator
        # hit exactly that ("why can't i see this answer... i want to revise it"). These
        # are settled, never open: they sort into the page's Settled group and carry
        # `settled: True` so nothing counts them as work owed.
        for rec in inbox.answered_questions(info.cfg.dir)[:SETTLED_CAP]:
            if str(rec.get("qid")) in seen:
                continue
            out.append({**rec, "routine": info.slug, "mode": "deferred",
                        "settled": True, **marker})
    return out

def open_decisions(server) -> list[dict]:
    """Every QUESTION-shaped decision across the instance, one shape — the Decisions page, the
    badge, the tab-open notifier, and the Web Push sender all read this. A record snoozed into
    the future carries `snoozed: True` (still open, still visible to runs — hidden by default
    on the user surfaces only). The four parts are memoized (module docstring); the snooze
    mark is the one clock-dependent step, so it is applied to the copies on every call.

    It is not everything a person has to decide. Queued PROPOSALS — a routine a scheduled
    run designed, a lane change, a met goal, a library commit that broke a routine — are a
    second record shape (`open_proposals`) with its own route and its own band on the page,
    so they stay out of THIS list (the page would render each twice); the surfaces that COUNT
    what waits on a person — the header badge, the tab notifier and the Web Push sender — read
    both lists.
    """
    items = file_backed_questions(server) + _audit_decisions(server)
    now = datetime.now(UTC)
    for item in items:
        if _snooze_active(item.get("snoozed_until"), now):
            item["snoozed"] = True
    return items

def open_proposals(server) -> list[dict]:
    """Every standing PROPOSAL (`rsched/messages/pending.py`), oldest first — the Decisions page's
    band, the header badge, the tab notifier and the Web Push sender all read this.

    MEMOIZED on the queue directory like the rest of this module: the badge's store fetches
    it on every bus event, and every write to the queue (`atomic_write` renames, `drop`
    unlinks) moves the directory's mtime. Until 2026-10 neither the badge nor the push counted
    proposals at all, so a met goal or a queued creation waited on the page unannounced.
    """
    from rsched.messages import pending

    queue = pending.pending_dir(server.routines_home)
    return memo.memoized(f"decisions:proposals:{queue}", [queue],
                         partial(pending.load_all, server.routines_home))


def _snooze_active(snoozed_until: object, now: datetime) -> bool:
    if not snoozed_until:
        return False
    try:
        until = datetime.fromisoformat(str(snoozed_until))
    except ValueError:
        return False
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return until > now
