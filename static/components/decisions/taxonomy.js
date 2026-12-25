// The Decisions inbox TAXONOMY: what the groups are, which filter chips exist, how the items
// are ordered, and what counts as urgent. Extracted from views/decisions/page.js (R2425), which was
// at its size ceiling (tests/size_ratchet.json) — and because "what the inbox's categories ARE"
// is a different responsibility from rendering and answering a card.
//
// The page is an inbox sorted by URGENCY, and its groups all promised a CONSUMER waiting on the
// operator. PROPOSALS do not (R2425): a routine that files a standing idea — a config patch it
// noticed, a rename it would do — has no run parked on the answer, and "the next run picks these
// up" was literally false for every item of that shape. They render BELOW the groups that wait,
// with every urgency affordance off, because a proposal that has sat three weeks is not LATE.
//
// The groups split BY CLASS, not by whose process is parked — D212 increment (c), the operator's
// *"Both axes: subject decides the default, the run may override it when the work is genuinely
// blocked"*. `class` (messages/askclass.py) answers "could the run do the work it was fired to do
// without this?"; `mode` only "did its process sit and wait?". Grouping by `mode` made the band
// that promised "a run is waiting on you" structurally empty — measured over the 282 records
// this instance had filed, `mode: "blocking"` was used 0 times — while a run that said
// `blocks_work: true` and then ENDED was demoted all the way to Proposals, the band whose own
// caption says nobody is waiting on it. So the two bands at the top are Blocking and Closing,
// and what is left of the old Deferred/Proposals pair is the consumer question `waitsOnYou`
// already answers.

import { TERMINAL } from "/static/lib/states.js";

/** Is this decision's answer awaited by a CONSUMER — a parked run, a live run's next turn, a
 *  conversation that resumes, the self-audit report?
 *
 *  DERIVED, never declared: the question record carries no "I am a proposal" field and R2425
 *  settled that it must not grow one. The signal is the ASKING RUN's liveness, which
 *  /api/questions already carries: readmodels/decisions/catalog.py links a deferred record to the run
 *  whose ts equals its `asked` and copies that run's `run_state` onto the row. A routine's
 *  deferred ask whose filing run has ENDED — or whose run dir is gone, so there is no
 *  `run_state` at all — has nobody waiting on it right now. It is the same derivation the
 *  card's own "answer & run now" button already makes, and that button exists for exactly
 *  these items: nothing consumes this answer until a run is fired.
 *
 *  What it does NOT capture: whether some FUTURE run will read the answer. That would need the
 *  asking routine's schedule, which this payload does not carry — so an ordinary deferred ask
 *  from a finished run reads as a proposal too. "Decide when you like" is still true of it;
 *  "the next run picks this up" was the claim that was not.
 */
export const waitsOnYou = (q) => {
  if (q.mode === "blocking") return true;            // a run is parked on it, right now
  if (q.meta) return true;                           // the self-audit report consumes it
  if (q.conversation || q.background) return true;   // read when that surface resumes
  return Boolean(q.run_state) && !TERMINAL.has(q.run_state);
};

/** The CLASS this decision carries — `"blocking"` or `"closing"` (D212 (c)).
 *
 *  `messages/askclass.of`, client-side, and the same three-step reading `engine/asks/closing.of_record`
 *  makes server-side — stated once here because the bands, the filter chips, the rank and the
 *  captions must all read one derivation or the toolbar and the page can disagree about a card:
 *
 *  1. a record whose asking run is PARKED on it (`mode === "blocking"`) is blocking whatever the
 *     key says — the run demonstrably could not go on without it;
 *  2. otherwise the recorded `class`, which is the asking run's own claim (increment (a));
 *  3. otherwise the SUBJECT default, for every record filed before the key existed: a typed
 *     access `request` means the run cannot reach the thing at all, so it is blocking; anything
 *     else is closing. That is `askclass.of`'s rule verbatim, and the conservative direction —
 *     an unknown value reads as closing rather than shouting.
 */
export const classOf = (q) => {
  if (q.mode === "blocking") return "blocking";
  if (q.class === "blocking" || q.class === "closing") return q.class;
  return Array.isArray(q.request) && q.request.length ? "blocking" : "closing";
};
export const isBlocking = (q) => classOf(q) === "blocking";

/** The decision TYPES settled otherwise than a plain answer, as the chip a card wears:
 *  [label, state]. A root command is red: a run holds a command bound for a root login. */
export const QTYPE_CHIPS = {
  "util-approval": ["util approval", "partial"],
  "command-approval": ["root command", "failed"],
  "request": ["access request", "partial"],
};

/** The proof state a decision's options have reached, or "" — the client's reading of the map
 *  `rsched/messages/proofs.py` stores on the record (D220). The RANK is that module's `_RANK`: a
 *  positive proof clears the row, so it outranks everything; `negative` is the loud case;
 *  `declined` says nothing about the decision, because nobody chose that option.
 *
 *  Derived here rather than served as a word, for the reason `waitsOnYou` is: the record
 *  carries the map and the map is the fact, so a second field saying what it means would be a
 *  copy to keep in sync. The order below is the only thing duplicated, and the engine test
 *  `tests/test_proofs.py` pins the same one.
 */
const PROOF_RANK = ["declined", "open", "in_progress", "negative", "positive"];
export const proofState = (q) => {
  const states = Object.values(q.proof || {})
    .map((e) => String(e?.state || "")).filter((s) => PROOF_RANK.includes(s));
  return states.length
    ? states.reduce((a, b) => (PROOF_RANK.indexOf(b) > PROOF_RANK.indexOf(a) ? b : a))
    : "";
};

/** Was this decision ANSWERED while nothing yet shows the work landed? (F795)
 *
 *  `rsched/messages/proofs.unproven`, client-side. A row with no proof map is FALSE — every decision
 *  filed before D220 is in that state, and this band must not re-open the instance's whole
 *  settled history. His rule: a decision stays open and visible until one option has a
 *  positive proof, or it is actively discarded or overridden.
 */
export const unproven = (q) => Boolean(q.answered)
  && ["open", "in_progress", "negative"].includes(proofState(q));

/** Answered, and NO run will ever read the answer (`readmodels/decisions/prospects`, 2026-11-09): its
 *  conversation finished during the turn it was filed in, or its routine is off or has no
 *  clock. It waits on the operator again — deliver it to a run, or settle it without one. */
export const undelivered = (q) => Boolean(q.answered) && !q.settled
  && q.pickup?.state === "never";

/** Answered, carrying a `config_patch` NOBODY HAS RULED ON — so the config change he just
 *  agreed to is still not live, and nothing said so.
 *
 *  Choosing an option on a card never applies its patch (the operator's own ruling: only the
 *  `approve & apply` button applies). That is deliberate, but the answered record said nothing
 *  about the second click still being owed — so four of his answered config decisions never
 *  reached a file at all, each sitting unapplied between one and ten days. He chose to see it
 *  as a STATE on this page rather than as silence.
 *
 *  `config_patch_applied === false` STRICTLY: a row where the field is ABSENT must not qualify.
 *  That exclusion is measured, not guessed. Across this instance's 159 patch-carrying answered
 *  records, 70 read `true`, 37 read `false` and 52 have no such field — and every absent one
 *  was consumed before the field existed (the newest of them months before the first `false`),
 *  while every `false` one is from after it. So absent means "nobody recorded a verdict",
 *  exactly as `unproven` refuses to re-open every decision filed before proofs existed.
 *
 *  A DISMISSED patch is not here either: that is the band's other exit, the operator deciding
 *  against the change (`rsched/messages/patchreceipt.DISMISSED`). Without it a row he had deliberately
 *  refused would be indistinguishable from one he had overlooked, and a band nobody can clear
 *  is ignored within a week. A `meta` row is an audit decision and carries no config at all.
 */
export const unapplied = (q) => Boolean(q.answered) && !q.withdrawn && !q.meta
  && Boolean(q.config_patch) && q.config_patch_applied === false
  && !q.config_patch_dismissed;

export const FILTERS = [["all", "All"], ["blocking", "Blocking"], ["closing", "Closing"],
                        ["meta", "Meta"], ["proposal", "Proposals"], ["undelivered", "Undelivered"],
                        ["unapplied", "Unapplied"], ["unproven", "Unproven"],
                        ["snoozed", "Snoozed"]];
export const SORTS = [["priority", "priority"], ["newest", "newest"], ["oldest", "oldest"],
                      ["routine", "routine"]];

/** Is this decision DISPOSED OF — settled, and never to be presented as a question again?
 *
 *  Two ways, and the second is F943's: the operator ANSWERED it (`answered`, derived from the
 *  inbox file or the durable archive), or the routine that asked TOOK THE CARD BACK
 *  (`withdrawn` — retracted, or superseded by a newer question). Every band below tested
 *  `!q.answered` alone, so a withdrawn row — which carries no answer by design, because nobody
 *  spoke — read as OPEN: it rendered an answer box for a question that no longer exists and
 *  the toolbar counted it among the things waiting on the operator.
 *
 *  ONE reading, here, because the bands, the filter counts and the view's card-shape choice
 *  must agree about which rows are history; two spellings of it is how a card comes to be
 *  counted in one place and rendered in another. */
export const disposed = (q) => Boolean(q.answered || q.withdrawn);

/** The one filter bucket a decision belongs to — so a proposal is filterable on its own
 *  instead of swelling Closing's count with items nothing is waiting for. The two question
 *  buckets are the CLASS (D212 (c)); `proposal` stays what R2425 made it, a CLOSING ask no
 *  consumer is waiting on at all. */
export const kindOf = (q) => (undelivered(q) ? "undelivered"
  : unapplied(q) ? "unapplied" : unproven(q) ? "unproven"
  : q.meta ? "meta"
  : !isBlocking(q) && !waitsOnYou(q) ? "proposal"
  : classOf(q));

const PROPOSAL = 3;
// An unapplied patch ranks with Undelivered, the other band that means "you answered, and it
// is yours again": both wait on the operator and neither is a question any more.
export const rank = (q) => (undelivered(q) ? 1 : unapplied(q) ? 1 : unproven(q) ? 4
  : disposed(q) ? 5
  : isBlocking(q) ? 0
  : q.meta ? 2
  : waitsOnYou(q) ? 1
  : PROPOSAL);

// inbox groups, strongest first — the priority sort renders these as sections
// [noun, what the group is, membership, does it wait on a person]
export const GROUPS = [
  // D212 (c): the CLASS, not the parked process. The captions state the class's own test, because
  // "a run is waiting on you" was false of the band in both directions — a parked run is one way
  // to be blocked, not the definition, and nothing waits on a run that already finished.
  ["Blocking", "a run could not do its job without your answer",
   (q) => !disposed(q) && isBlocking(q), true],
  ["Closing", "the run finished without it — your answer shapes the next one",
   (q) => !disposed(q) && !q.meta && !isBlocking(q) && waitsOnYou(q), true],
  ["Meta", "system-level decisions", (q) => !disposed(q) && q.meta, true],
  // ANSWERED, but nothing will read the answer: it is the operator's again, so it WAITS.
  ["Undelivered", "you answered, but no run will ever read it — deliver it or settle it",
   undelivered, true],
  // ANSWERED, and the config change the card proposed is STILL NOT LIVE — because answering
  // never applies a patch and nothing used to say the second click was owed. It WAITS on him:
  // nobody else can apply it or rule against it. Two exits, both on the card: `approve & apply`
  // (unchanged), or dismiss the patch.
  ["Unapplied", "you answered, and the config change is still not applied — apply it or "
   + "dismiss it", (q) => unapplied(q) && !undelivered(q), true],
  // Below everything that waits, above what is already answered: nobody is waiting, so it is
  // not urgent — but it is still OPEN, so it is not settled either. `waits: false` keeps the
  // console's one colour for a person being waited on off this count.
  ["Proposals", "considered ideas, decide when you like",
   (q) => !disposed(q) && !isBlocking(q) && !q.meta && !waitsOnYou(q), false],
  // D220/F795: ANSWERED, and nothing has yet shown the work landed. Above Settled because the
  // item is not finished, below everything that waits because it is not a question — his hard
  // constraint is that a row whose proof is unproven is never re-presented as an unanswered
  // one. `waits: false` keeps the console's "a person is waited on" colour off a count of
  // decisions he has already made.
  ["Unproven", "answered, and nothing yet shows the work landed",
   (q) => unproven(q) && !undelivered(q) && !unapplied(q), false],
  ["Settled", "what you answered, and what became of it",
   (q) => disposed(q) && !unproven(q) && !undelivered(q) && !unapplied(q), false],
];

/** Does the TOOLBAR count this row among what waits on the operator — the one reading the
 *  filter chips, the `All` count and the page's "does anything need me?" note all share?
 *
 *  DERIVED FROM `GROUPS`, which already declares `waits` per band, rather than from `disposed`
 *  alone. Counting only `!disposed(q)` was right when every band that waited held an open
 *  question, and wrong the moment a band held ANSWERED rows that are the operator's again:
 *  Undelivered ("no run will ever read it") and Unapplied ("the config change is still not
 *  applied") are `waits: true` by their own taxonomy, so every row in them is waited on by a
 *  person — and every one of them is `answered` by construction. Their chips therefore read
 *  `· 0` and were DISABLED for the rows they contain: the band was visible in the priority
 *  sort and could not be filtered to.
 *
 *  Reading the flag instead of naming the two bands keeps the one place that decides whether a
 *  band waits — add a band with `waits: true` and its chip counts, with nothing else to change.
 *  Unproven and Settled carry `waits: false`, so an answered row that only lacks a proof stays
 *  out, which is the same boundary the console's "a person is waited on" colour already draws.
 */
const WAITING = GROUPS.filter(([, , , waits]) => waits).map(([, , match]) => match);
export const counted = (q) => !disposed(q) || WAITING.some((match) => match(q));

/** Is this decision HISTORY — answered and owing nothing (Unproven, Settled) but for a NEGATIVE
 *  proof, the one alarm? History is the answered view's; everything else is the inbox's. One
 *  reading, because the page's split and a link to a card must agree on which view holds it. */
export const inHistory = (q) => disposed(q) && !counted(q) && proofState(q) !== "negative";

export const EXPIRING_MS = 30 * 60 * 1000;   // a blocking ask this close to its timeout is LOUD
export const expiringSoon = (q) => q.mode === "blocking" && q.expires
  && new Date(q.expires).getTime() - Date.now() < EXPIRING_MS;

const byAsked = (a, b) => String(a.asked || "").localeCompare(String(b.asked || ""));
const byDeadline = (a, b) =>
  String(a.expires || "9999").localeCompare(String(b.expires || "9999")) || byAsked(a, b);

/** The priority order the page renders as sections: group first, then — inside a group that
 *  WAITS — soonest deadline, then oldest. A proposal is never ranked by lateness: inside its
 *  group the items sit by routine, so the oldest one is not presented as the most overdue. */
const byPriority = (a, b) => rank(a) - rank(b)
  || (rank(a) === PROPOSAL ? String(a.routine || "").localeCompare(String(b.routine || ""))
        || byAsked(a, b)
      : byDeadline(a, b));

/** Order a filtered list for one toolbar sort. Non-priority sorts render flat (no sections). */
export function sortQuestions(qs, sort) {
  if (sort === "priority") return [...qs].sort(byPriority);
  if (sort === "oldest") return [...qs].sort(byAsked);
  if (sort === "newest") return [...qs].sort((a, b) => byAsked(b, a));
  if (sort === "routine") {
    return [...qs].sort((a, b) =>
      a.routine.localeCompare(b.routine) || rank(a) - rank(b) || byAsked(a, b));
  }
  return [...qs];
}
