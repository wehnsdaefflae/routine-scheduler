"""Watch the library's git HEAD, and turn a revision that BREAKS a routine into a decision.

The two interactive writers are gated: the engine's authoring actions carry the blast radius in
their approval question, and the Library tab's save carries a confirm digest. Neither catches
what arrives with no writer at all — the library-sync routine's `git pull`, an edit made on
disk, a container restored from a bundle. Those are legitimate ways for the library to move, and
they are exactly the ones nobody is looking at when they happen.

The library is a git repo, so every such change has a commit. This compares HEAD against the
last seen value and, on a change, re-resolves every routine. It runs on its own interval
(CHECK_EVERY_S) rather than on every 5s scheduler tick: a `rev-parse` is cheap but it is still
a FORK, at one per tick ~17k of them a day, on the same loop executor the machine-queue refresh
and every run's llm tailer draw from — to watch a value that moves a few times a day.

What it does with a break is deliberately NOT a new channel. A routine that can no longer reach
a secret needs a DECISION (expose it, withhold it, unbind the rule), which is what the Decisions
page already settles on entity ids from the existing vocabulary; and `pending.py` already queues
records for that page with no live run behind them. So a break becomes a pending record, and
inherits the page, the audit trail and browser push without inventing an outbound send — which
the 0.230.0 decision forbids anyway.

A record lives exactly as long as its gap. Every re-resolve withdraws the records whose gap has
closed — on a library change, at a process's first check, and every SWEEP_EVERY_S while any is
open — because a gap closes without the library moving too: a secret added to the store, a
settings accept on the routine page, a routine archived.

Two things this watcher says are deliberately keyed on the GAP rather than on the library's
latest motion (F604), because keying them on the commit that happened to arrive is what asked
the operator twice and blamed the wrong change for it:

- a question he ANSWERED stays answered. His only answer to a drift card is `dismiss`, which
  drops the record — so until the answer itself was written down (`library_drift`), the next
  commit found no open record and queued the identical question. A gap that genuinely changes
  (a different node, a different stated reason) is a new question and is still asked;
- the record names what OPENED the gap, not what arrived with it. This compares HEADs, so the
  commit it noticed a gap at is merely the newer of the two; the commits in the missed range
  that touched the gap's own library files are what the claim rests on, and where that identifies
  nothing the record says so instead of implying a cause.
"""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import time

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.git import libgit
from rsched.health.health_events import log_health_event

log = logging.getLogger("rsched.library_watch")

#: The linter's two UNREADABLE verdicts (`workflows/lint.lint_workflow_py`), which it returns
#: alone because nothing further can be checked on a file it could not read: invalid Python,
#: and a META that is not a plain literal. Every other problem it reports is style — real, and
#: the Library tab's business, not a reason to tell the whole fleet something is broken.
_UNREADABLE_RE = re.compile(r"invalid Python \(|no `META = \{\.\.\.\}` dict literal found"
                            r"|is not a plain literal")

# Where the last-seen HEAD lives: engine-owned derived state beside the other control files,
# never config. A missing marker means "first boot" and records the current HEAD without
# reporting — the alternative is every fresh install announcing its whole library as drift.
_MARKER = ".control/library-head.json"

#: How often HEAD is actually read. The library moves a handful of times a day — a sync pull, a
#: hand edit, a restore — and what this produces is a Decisions-page record a person reads later,
#: so a minute of latency costs nothing and 11 of every 12 forks were pure tax.
CHECK_EVERY_S = 60.0

#: How often the OPEN drift records are re-resolved while the library stands still. A gap can
#: close with no library change at all (a secret added to the store, a routine's own settings
#: accepted), and a record whose gap is closed asks for a decision nobody needs to make. Only
#: while records are open, and never more than this often: each pass resolves every routine.
SWEEP_EVERY_S = 600.0


def _read(repo, *args: str) -> str:
    """One git read against the library repo, through the package's single invoker.

    The guard stays here rather than in `libgit.git`: that function is best-effort about
    git's own exit status but does not catch a MISSING repo or a missing git binary, and
    letting either reach `tick`'s catch-all would `log.exception` on every check. Both are
    ordinary states for this watcher — a fresh install has no library repo yet — so they
    are an empty string, which `_check` reads as "nothing to compare".
    """
    try:
        out = libgit.git(repo, *args)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def _head(repo) -> str:
    return _read(repo, "rev-parse", "HEAD")


def _subject(repo, rev: str) -> str:
    return _read(repo, "log", "-1", "--format=%s", rev)


class LibraryWatch:
    """Scheduler-tick companion: notice that the library moved, and say who it broke."""

    def __init__(self, server: ServerConfig):
        self.server = server
        self._seen: str | None = None
        self._last_check: float | None = None   # monotonic stamp of the last HEAD read
        self._last_sweep: float | None = None   # ... and of the last re-check of open records

    async def tick(self) -> None:
        now = time.monotonic()
        if self._last_check is not None and now - self._last_check < CHECK_EVERY_S:
            return
        self._last_check = now
        try:
            await asyncio.to_thread(self._check)
        except Exception:
            # A watcher must never take the scheduler down with it: the whole value here is
            # noticing a problem, and a diagnostic that can stop the daemon is a bigger one.
            log.exception("library watch tick failed")

    def _check(self) -> None:
        repo = self.server.libraries_home
        head = _head(repo)
        if not head:
            return                                 # not a git repo (or git is unavailable)
        marker = self.server.routines_home / _MARKER
        saved = read_json(marker)
        saved = saved if isinstance(saved, dict) else {}
        if self._seen is None:
            self._seen = str(saved.get("head") or "")
        if head == self._seen:
            self._sweep()
            return
        prev, first_boot = self._seen, not self._seen
        self._seen = head
        # The lint verdict rides the marker, so the row is filed once per HEAD however often
        # the daemon restarts — the standing-condition cadence, remembered on disk rather than
        # on this object (the obligation watch's in-memory day latch re-fires on every boot).
        broken = self._unreadable()
        if broken and broken != (saved.get("unreadable") or []):
            self._report_unreadable(head, broken)
        atomic_write_json(marker, {"head": head, "subject": _subject(repo, head),
                                   **({"unreadable": broken} if broken else {})})
        if first_boot:
            return          # nothing to compare against; record and stay quiet
        # `prev` is the range this check MISSED, which is where the commit that opened a gap
        # has to be looked for — the HEAD it was noticed at is only the newer end of it.
        self._report(head, str(prev))

    def _unreadable(self) -> list[str]:
        """The library docs that no longer PARSE, as `"<file>: <first problem>"`, sorted.

        Narrowed to the failures that make a doc unusable rather than imperfect: a workflow
        pattern whose Python is invalid cannot be read at all, and everything materialized from
        it fails at the moment someone asks for it. Style problems the same linter reports are
        left out on purpose — they are the Library tab's business, not the fleet's.
        """
        from rsched.library import library_reads

        try:
            verdicts = library_reads.lint(self.server.libraries_home)
        except Exception:        # a linter that cannot run must not stop the watcher
            log.exception("library watch: the lint pass raised")
            return []
        return sorted(f"{name}: {problems[0]}" for name, problems in verdicts.items()
                      if problems and _UNREADABLE_RE.search(problems[0]))

    def _report_unreadable(self, head: str, broken: list[str]) -> None:
        """File the unreadable docs on the health stream — the fleet-wide surface, because the
        damage is not one routine's: `converse.py` broke conversation creation for everyone.

        Reported at a FIRST boot too, unlike drift: a doc that does not parse is true in itself
        rather than relative to a HEAD this process never saw, and staying quiet about it is
        how it went unseen for 30 hours in the first place.
        """
        log_health_event(self.server.routines_home, "library_doc_unreadable",
                         routine="(library)", run_id="",
                         detail=f"{len(broken)} library document(s) do not parse at {head[:8]}"
                                f" — {'; '.join(broken)}",
                         docs=len(broken))
        log.error("library documents do not parse: %s", "; ".join(broken))

    def _report(self, head: str, prev: str) -> None:
        """Re-resolve every routine: withdraw the records whose gap closed, and queue a decision
        for each routine that is now broken.

        Only BLOCKING rows queue. An interrupt already asks the user at the moment it matters,
        and queueing those too would turn a genuine signal into a list nobody reads.

        A gap the operator has ALREADY ANSWERED is not asked again (`library_drift`): his only
        answer to a drift card is `dismiss`, which drops the record, so before F604 the next
        library commit — about anything — found no open record and re-queued the identical
        question. Both the open records and the settled answers are matched on the gap's
        FINGERPRINT rather than on its entity alone, so a gap that genuinely changed (a
        different node, a different stated reason) is still a new question.
        """
        from rsched.library import library_drift
        from rsched.messages import pending

        home = self.server.routines_home
        if not home.is_dir():
            return
        gaps, resolved = self._resolve()
        # His answers as they stand BEFORE the withdrawal — the only place a re-ask can be
        # explained from (F609). A gap whose stated reason WIDENS retires its own settlement in
        # `_withdraw_closed`: the fingerprint that answer was keyed on is no longer live, which
        # is exactly what makes the widened gap a new question. So by the time the question is
        # queued, the answer it supersedes is already gone from the store.
        answered = library_drift.load(home)
        self._withdraw_closed(gaps, resolved)
        # The SKIP still reads the store AFTER the withdrawal: a settlement that was retired
        # because its gap closed must not silence the gap opening again.
        settled = library_drift.load(home)
        already = {library_drift.of_record(rec)
                   for rec in pending.load_all(home) if rec.get("kind") == "library-drift"}
        for key, (slug, node) in gaps.items():
            gap = library_drift.fingerprint(slug, node)
            if gap in already or gap in settled:
                continue              # one record per gap, and an answered gap stays answered
            # `pending.identity` still dedupes on the ENTITY, so a gap whose reason widens
            # while its card is still OPEN updates nothing and keeps the one card — the card
            # the operator has not read yet already points at this entity.
            trigger = library_drift.trigger(head, node, self._opened_by(prev, head, node))
            # A gap he has answered BEFORE, in another form: the fingerprint says this is a new
            # question, and the record has to say WHY (F609) — otherwise a re-ask he was right to
            # receive reads exactly like the defect of being asked twice.
            reask = library_drift.reask_reason(answered, slug, node)
            fields = {"entity": key, "gap": gap, "node": node, "head": head,
                      "trigger": trigger}
            if reask:
                fields["reask"] = reask
            pending.queue(
                self.server, kind="library-drift", routine=slug, run_id="", fields=fields,
                summary=f"{slug}: {node['id']} — {node['why']}. {trigger}"
                        + (f" {reask}" if reask else ""))
            log.info("library drift: %s — %s", key, trigger)

    def _opened_by(self, prev: str, head: str, node: dict) -> list[tuple[str, str]]:
        """The commits in this change that touched THIS gap's own library files, newest first.

        The honest half of F604: the watcher compares HEADs, so the commit it noticed the gap at
        is merely the newer of the two and naming it as the cause was never a claim this module
        could support. What it CAN support is the history over the range it actually missed,
        narrowed to the files the gap is about (`library_drift.source_paths`). A `prev` the repo
        no longer holds (a restored bundle, a rewritten history) makes the range unreadable,
        which `_read` turns into no commits — and `library_drift.trigger` then says what is
        known instead of implying a cause.
        """
        from rsched.library import library_drift

        paths = library_drift.source_paths(node)
        if not (prev and paths):
            return []
        out = _read(self.server.libraries_home, "log", "--format=%H %s",
                    f"{prev}..{head}", "--", *paths)
        commits = []
        for line in out.splitlines():
            sha, _, subject = line.partition(" ")
            if sha:
                commits.append((sha, subject))
        return commits

    def _sweep(self) -> None:
        """Re-check the open drift records while the library stands still: at a process's first
        check (a record the previous process left may be closed by now), then every
        SWEEP_EVERY_S. Queueing stays with a library change.

        The guard skips the resolve — every routine, every library read — when there is nothing
        it could retire. That is BOTH kinds of state `_withdraw_closed` maintains: the open
        records, and the operator's settled answers, which live exactly as long as their gaps
        (`library_drift`). Asking only about the records left a settlement alive after its gap
        closed, because answering a card is what REMOVES the record — so the one thing that
        made a sweep necessary was the one thing that switched it off.
        """
        from rsched.library import library_drift
        from rsched.messages import pending

        now = time.monotonic()
        if self._last_sweep is not None and now - self._last_sweep < SWEEP_EVERY_S:
            return
        self._last_sweep = now
        home = self.server.routines_home
        if not home.is_dir():
            return
        open_records = any(r.get("kind") == "library-drift" for r in pending.load_all(home))
        if not open_records and not library_drift.load(home):
            return
        self._withdraw_closed(*self._resolve())

    def _resolve(self) -> tuple[dict[str, tuple[str, dict]], set[str]]:
        """Every blocking gap on every routine, keyed `<slug>:<node id>`, and the slugs that
        resolved — a routine that did not load or resolve says nothing about its records.
        """
        from rsched.config import load_routine
        from rsched.setup.surface import routine_surface

        self._last_sweep = time.monotonic()
        gaps: dict[str, tuple[str, dict]] = {}
        resolved: set[str] = set()
        home = self.server.routines_home
        for d in sorted(p for p in home.iterdir() if p.is_dir() and not p.name.startswith(".")):
            cfg, _ = load_routine(d)
            if cfg is None:
                continue
            try:
                surface = routine_surface(self.server, cfg)
            except (OSError, ValueError):
                continue
            resolved.add(cfg.slug)
            for node in surface["nodes"]:
                # a gap the routine's OWN config or recipe owns (the outcome row) is never the
                # library's doing, so it is never filed as library drift
                if node["severity"] == "blocks" and "recipe" not in node.get("source", {}):
                    gaps[f"{cfg.slug}:{node['id']}"] = (cfg.slug, node)
        return gaps, resolved

    def _withdraw_closed(self, gaps: dict[str, tuple[str, dict]], resolved: set[str]) -> None:
        """Drop every drift record whose gap is closed — the secret was added, the rule unbound,
        a library change retired what the record named. A routine that no longer exists takes
        its records with it; one that did not resolve keeps them.

        The operator's SETTLED answers go the same way, on the same rule: a settlement lives
        exactly as long as the gap it answers, so a gap that closes and opens again later is a
        new question rather than a silence nobody chose (`library_drift`).
        """
        from rsched.library import library_drift
        from rsched.messages import pending

        home = self.server.routines_home
        for rec in pending.load_all(home):
            if rec.get("kind") != "library-drift":
                continue
            slug = str(rec.get("routine") or "")
            entity = str((rec.get("fields") or {}).get("entity") or "")
            gone = not (home / slug / "routine.yaml").is_file()
            if gone or (slug in resolved and entity not in gaps):
                pending.drop(home, str(rec["id"]))
                log.info("library drift closed: %s", entity)
        live = {library_drift.fingerprint(slug, node) for slug, node in gaps.values()}
        stale = [key for key, was in library_drift.load(home).items()
                 if not (home / str(was.get("routine") or "") / "routine.yaml").is_file()
                 or (str(was.get("routine") or "") in resolved and key not in live)]
        for key in library_drift.forget(home, stale):
            log.info("library drift settlement retired, its gap is closed: %s", key)
