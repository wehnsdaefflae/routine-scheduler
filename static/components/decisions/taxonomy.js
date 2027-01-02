// What kind of decision a record is: its band on the Decisions page, its filter chip, its order,
// and whether it waits on the operator. Every reader of those — the page, the header badge, the
// activity feed — asks here, so a card is never counted in one place and drawn in another.
//
// The bands on top split by CLASS (could the run do its work without the answer?), not by whether a
// process is parked. A proposal has no consumer waiting at all, so nothing about it is urgent.

import { TERMINAL } from "/static/lib/states.js";

/** Does something wait to read this answer — a parked run, a live run's next turn, a conversation
 *  that resumes, the self-audit report? Derived from the asking run's state: a routine's ask whose
 *  run has ended, or is gone, has nobody waiting on it now. */
export const waitsOnYou = (q) => {
  if (q.mode === "blocking" || q.meta || q.conversation || q.background) return true;
  return Boolean(q.run_state) && !TERMINAL.has(q.run_state);
};

/** Could the asking run not do its job without the answer? A parked run could not, whatever the
 *  record says; then the record's own `class` decides; without one, only an access request blocks
 *  (the rule of rsched/messages/askclass.py). */
export const isBlocking = (q) => {
  if (q.mode === "blocking") return true;
  if (q.class === "blocking" || q.class === "closing") return q.class === "blocking";
  return Array.isArray(q.request) && q.request.length > 0;
};

//: Weakest to strongest, the order of rsched/messages/proofs.py: a positive proof clears a
//: decision, and a declined option says nothing about it. `self_attested` — the state an
//: option gets when nothing here can check its predicate — clears a decision too, but ranks
//: under `negative` so it never quiets a sibling whose check came back absent.
const PROOF_RANK = ["declined", "open", "in_progress", "self_attested", "negative", "positive"];
//: The states that leave a decision waiting, the copy of `proofs.UNPROVEN_STATES`.
const UNPROVEN_STATES = ["open", "in_progress", "negative"];

/** The strongest proof state among a decision's options, or "" when none is recorded. */
export const proofState = (q) => {
  const ranks = Object.values(q.proof || {})
    .map((entry) => PROOF_RANK.indexOf(String(entry?.state || "")));
  return PROOF_RANK[Math.max(-1, ...ranks)] ?? "";
};

/** Answered, and nothing yet shows the work landed. A row without a proof map is not: nobody asked
 *  for a proof of it, and neither is one whose check nobody here can run — that one says so as
 *  `self_attested` rather than waiting for a verdict that cannot arrive. */
export const unproven = (q) => Boolean(q.answered)
  && UNPROVEN_STATES.includes(proofState(q));

/** Answered, and no run will ever read the answer: it waits on the operator again, to be delivered
 *  to a run or settled without one. */
export const undelivered = (q) => Boolean(q.answered) && !q.settled
  && q.pickup?.state === "never";

/** Answered, and nobody has ruled on the config change the card proposed: answering never applies
 *  one. Strictly `false`: an absent verdict means nobody recorded one, not that one is owed.
 *  `patchreceipt.unruled` is the server's copy of this test. */
export const unapplied = (q) => Boolean(q.answered) && !q.withdrawn && !q.meta
  && Boolean(q.config_patch) && q.config_patch_applied === false
  && !q.config_patch_dismissed;

/** Settled, never to be presented as a question again: the operator answered it, or the routine
 *  that asked took the card back. */
export const disposed = (q) => Boolean(q.answered || q.withdrawn);

export const FILTERS = [["all", "All"], ["blocking", "Blocking"], ["closing", "Closing"],
                        ["meta", "Meta"], ["proposal", "Proposals"], ["undelivered", "Undelivered"],
                        ["unapplied", "Unapplied"], ["unproven", "Unproven"],
                        ["snoozed", "Snoozed"]];
export const SORTS = [["priority", "priority"], ["newest", "newest"], ["oldest", "oldest"],
                      ["routine", "routine"]];

//: The page's sections, top to bottom. `waits` is whether a person is waited on, which colours the
//: heading and fills the counts; `rank` is the band's urgency, shared by bands of equal weight.
export const BANDS = [
  { key: "blocking", noun: "Blocking", rank: 0, waits: true,
    explain: "a run could not do its job without your answer" },
  { key: "closing", noun: "Closing", rank: 1, waits: true,
    explain: "the run finished without it — your answer shapes the next one" },
  { key: "meta", noun: "Meta", rank: 2, waits: true, explain: "system-level decisions" },
  { key: "undelivered", noun: "Undelivered", rank: 1, waits: true,
    explain: "you answered, but no run will ever read it — deliver it or settle it" },
  { key: "unapplied", noun: "Unapplied", rank: 1, waits: true,
    explain: "you answered, and the config change is still not applied — apply it or dismiss it" },
  { key: "proposal", noun: "Proposals", rank: 3, waits: false,
    explain: "considered ideas, decide when you like" },
  { key: "unproven", noun: "Unproven", rank: 4, waits: false,
    explain: "answered, and nothing yet shows the work landed" },
  { key: "settled", noun: "Settled", rank: 5, waits: false,
    explain: "what you answered, and what became of it" },
];
const BY_KEY = new Map(BANDS.map((band) => [band.key, band]));

/** The band `q` has as a question, whatever became of it since. */
const askedAs = (q) => (q.meta ? "meta" : isBlocking(q) ? "blocking"
  : waitsOnYou(q) ? "closing" : "proposal");

/** The key of the one band a decision sits in. */
export const bandOf = (q) => (undelivered(q) ? "undelivered" : unapplied(q) ? "unapplied"
  : unproven(q) ? "unproven" : disposed(q) ? "settled" : askedAs(q));

/** The filter chip a decision answers to: its band, and for a settled one the kind it was asked
 *  as — history has its own view, not a chip. */
export const kindOf = (q) => (bandOf(q) === "settled" ? askedAs(q) : bandOf(q));

/** Does the toolbar count this row? Every open one, and the answered ones whose band waits. */
export const counted = (q) => !disposed(q) || BY_KEY.get(bandOf(q)).waits;

/** Does this row belong to the answered view: disposed of and owing nothing? A NEGATIVE proof is
 *  the exception, the one alarm about a decision already made. */
export const inHistory = (q) => disposed(q) && !counted(q) && proofState(q) !== "negative";

const EXPIRING_MS = 30 * 60 * 1000;
/** Is a parked run about to go on without the answer? */
export const expiringSoon = (q) => q.mode === "blocking" && q.expires
  && new Date(q.expires).getTime() - Date.now() < EXPIRING_MS;

const rank = (q) => BY_KEY.get(bandOf(q)).rank;
const text = (value) => String(value || "");
const byAsked = (a, b) => text(a.asked).localeCompare(text(b.asked));
const byRoutine = (a, b) => text(a.routine).localeCompare(text(b.routine));
const byDeadline = (a, b) =>
  String(a.expires || "9999").localeCompare(String(b.expires || "9999")) || byAsked(a, b);

/** Most urgent first: soonest deadline, then oldest. Proposals go by routine instead, so the
 *  oldest is not presented as the most overdue. */
const byPriority = (a, b) => rank(a) - rank(b)
  || (bandOf(a) === "proposal" ? byRoutine(a, b) || byAsked(a, b) : byDeadline(a, b));

const COMPARE = {
  priority: byPriority,
  oldest: byAsked,
  newest: (a, b) => byAsked(b, a),
  routine: (a, b) => byRoutine(a, b) || rank(a) - rank(b) || byAsked(a, b),
};

/** `qs` ordered for one toolbar sort, as a new list. */
export const sortQuestions = (qs, sort) => [...qs].sort(COMPARE[sort]);
