// ONE reader of /api/machine for the whole console: the dock, the nav link, the Machine page and the
// network page subscribe, so the daemon's load does not depend on which page is open.
//
// The machine publishes nothing onto the bus, so this POLLS, and only while somebody can see the
// result: a hidden tab skips its round, coming back reads at once, and with no subscriber left the
// timer stops. An instance where nobody uses the machine is asked far less often.

import { api } from "/static/data/api.js";

const EVERY_MS = 5000;
const IDLE_ROUNDS = 12;        // rounds between two reads while nobody uses the machine

let snapshot = null;           // the last answer; after a failed read the last rows, state "unknown"
let inflight = null;
let timer = null;
let skipped = 0;
const subscribers = new Set();

/** What is shown when the console itself could not ask: nothing is known, and nobody is dropped.
 *  `neverRead` says that there was no answer yet, so that even who uses the machine is unknown;
 *  `refused` that this console's login may not ask. */
const unread = (err) => ({ ...(snapshot || { users: [], needed_by: [], viewable: false, neverRead: true }),
  state: "unknown", error: err.message || String(err), unread: true,
  refused: err.status === 401 || err.status === 403 });

function read() {
  skipped = 0;
  const mine = api("/api/machine")
    .then((answer) => ({ ...answer, unread: false }), unread)
    .then((next) => {
      if (inflight !== mine) return snapshot;      // a read begun later answers for this one
      inflight = null;
      snapshot = next;
      for (const fn of [...subscribers]) {
        try { fn(snapshot); } catch { /* one bad reader must not starve the others */ }
      }
      return snapshot;
    });
  inflight = mine;
  return mine;
}

function tick() {
  if (document.hidden || inflight) return;
  const nobody = snapshot && !snapshot.unread && !snapshot.users.length;
  if (nobody && ++skipped < IDLE_ROUNDS) return;
  read();
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && subscribers.size) read();
});

/** Read now; resolves to the snapshot, never rejects. A read already out is overtaken, because it may
 *  have left before the change its caller wants to see. */
export function loadMachine() { return read(); }

/** Register a reader: told the last snapshot at once, if there is one, and every read from now on.
 *  Returns its unsubscribe, which stops the poll once nobody is left. */
export function subscribeMachine(fn) {
  subscribers.add(fn);
  timer ??= setInterval(tick, EVERY_MS);
  if (snapshot) fn(snapshot);
  return () => {
    subscribers.delete(fn);
    if (!subscribers.size) { clearInterval(timer); timer = null; }
  };
}
