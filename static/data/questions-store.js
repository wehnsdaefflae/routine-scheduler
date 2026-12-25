// ONE reader of /api/questions for the whole console: one bus listener, one cadence, one read in
// flight, many subscribers (the badge, the notifier, the Decisions page, the inline answer forms).
//
// A snapshot is `{ items, settledTotal, settled, proposals, at }`:
//   items         every open decision, and the newest `settled` answered ones — 0 unless a mounted
//                 reader asked for history with wantSettled(); settledTotal says how many exist
//   proposals     /api/pending-creations, which wait on a person exactly as a question does; a
//                 failed read of them keeps the last list rather than blanking the count
//   at            when it was ASKED for: a form opened later must not be closed by an older list

import { api } from "/static/data/api.js";

const MIN_MS = 3000;    // a leading read, then at most one per window, plus one trailing
// These fire several times a second while a run works and cannot touch a decision. Nothing else is
// skipped: `run_state` is the bus's only word that a run has asked a blocking question.
const SKIP = new Set(["llm_task", "llm_process"]);

let snapshot = null;
let inflight = null;                   // { promise, settled } — the read most recently begun
let drawnShown = null;                 // what the subscribers last painted (drawn())
let cooldown = null, trailing = false;
let wanted = 0;                        // settled rows a mounted reader asked for (wantSettled)
const subscribers = new Set();

// What THIS console answered, and when. A read that began before an answer landed still lists that
// question as open, and painting it would put a live answer button back over the card just settled.
// So a snapshot older than the answer cannot speak for that question; the first read begun after it
// can, and drops the entry — the server stays the authority on everything else.
const answeredHere = new Map();        // qid -> { at, text }

/** Record that THIS console answered `qid`. Not for an ask-back reply: that question stays open. */
export function markAnswered(qid, text = "") {
  if (qid) answeredHere.set(qid, { at: Date.now(), text });
}

function healed(items, at) {
  if (!answeredHere.size || !Array.isArray(items)) return items;
  return items.map((q) => {
    const mark = answeredHere.get(q.qid);
    if (!mark) return q;
    if (at > mark.at) { answeredHere.delete(q.qid); return q; }   // read after the answer
    return q.answered ? q : { ...q, answered: true, answer: q.answer || mark.text };
  });
}

/** What the readers DRAW of a snapshot, for telling a new list from the same one read again. */
function drawn(snap) {
  return snap && JSON.stringify([snap.items, snap.proposals, snap.settledTotal]);
}

function fetchNow(fromBus = false) {
  // join a read in flight only when it asked for at least the history wanted NOW
  if (inflight && inflight.settled >= wanted) {
    if (!fromBus) inflight.explicit = true;   // a reader that asked has joined it
    return inflight.promise;
  }
  const at = Date.now();
  const settled = wanted;
  const record = { settled, explicit: !fromBus };
  const promise = Promise.all([
    api(settled ? `/api/questions?settled=${settled}` : "/api/questions"),
    api("/api/pending-creations").catch(() => snapshot?.proposals ?? []),
  ])
    .then(([page, proposals]) => {
      // two reads can overlap: only the one begun LAST may speak
      if (snapshot && snapshot.at > at) return snapshot;
      snapshot = { items: healed(page.items, at), settledTotal: page.settled_total,
                   settled, proposals, at };
      // Subscribers repaint by REPLACING their nodes, which closes what a reader had expanded, so
      // a bus event that changed nothing here repaints nothing. A read somebody ASKED for always
      // does: some surfaces paint their first state from the broadcast alone.
      const shown = drawn(snapshot);
      if (record.explicit || shown !== drawnShown) {
        drawnShown = shown;
        for (const fn of [...subscribers]) {
          try { fn(snapshot); } catch { /* one bad reader must not starve the others */ }
        }
      }
      return snapshot;
    }, (err) => {
      // it may have been a surface's first read, which now waits for the next broadcast: forget
      // what was painted, so the next success reaches it even with an unchanged list
      drawnShown = null;
      throw err;
    })
    .finally(() => { if (inflight?.promise === promise) inflight = null; });
  record.promise = promise;
  inflight = record;
  return promise;
}

/** How many SETTLED decisions the next reads carry. The page that shows history sets it, and sets
 *  it back to 0 when it unmounts. */
export function wantSettled(n) { wanted = Math.max(0, n | 0); }

/** Read now, joining a read in flight. REJECTS on failure: the reader that asked can say so. */
export function loadQuestions() { return fetchNow(); }

/** Register a reader of what happens NEXT; returns its unsubscribe. The current snapshot is not
 *  delivered: a reader does its own first loadQuestions(), and would otherwise paint twice. */
export function subscribeQuestions(fn) {
  subscribers.add(fn);
  return () => subscribers.delete(fn);
}

function schedule() {
  if (cooldown) { trailing = true; return; }
  // a read in flight was asked for BEFORE this event and may not carry it: join it, and owe the
  // trailing read
  if (inflight) trailing = true;
  fetchNow(true).catch(() => { /* the daemon lamp reports the link; the last list stands */ });
  cooldown = setTimeout(() => {
    cooldown = null;
    if (trailing) { trailing = false; schedule(); }
  }, MIN_MS);
}

window.addEventListener("rsched-bus", (e) => {
  if (!subscribers.size) return;
  if (SKIP.has(e.detail?.event)) return;
  schedule();
});
