// The rail's two counts of what waits on a PERSON: open decisions, and blocks only the operator can
// clear. The badge's colour means "you are the next mover", so nothing merely alive may wear one.

import { api } from "/static/data/api.js";
import { subscribeQuestions } from "/static/data/questions-store.js";
import { plural } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { counted } from "/static/components/decisions/taxonomy.js";

// Blocks are filed by daily watchers and the scheduler's tick, so a minute is finer than what it
// measures.
const BLOCKED_MS = 60000;

function paint(id, count, title) {
  const badge = document.getElementById(id);
  if (!badge) return;
  badge.textContent = count;
  badge.title = title;
  badge.hidden = count === 0;
}

/** The decisions the Decisions page counts as waiting, by its own predicate — a badge and a band
 *  that disagree teach the reader to trust neither — plus the standing proposals. A snoozed one
 *  stays silent. */
function paintDecisions({ items, proposals = [] }) {
  const open = items.filter((q) => counted(q) && !q.snoozed).length + proposals.length;
  paint("q-badge", open, open ? `${open} waiting on you` : "");
}

/** The operator's share of the blocked work. Which rows those are, and the sentence saying what to
 *  do about each, is the server's judgement (readmodels/health/operator_blocks.py). It counts ROWS,
 *  one per thing to go and fix, not occurrences. */
async function paintBlocked(reads) {
  const isNewest = reads.begin();
  let blocked;
  try { blocked = await api("/api/health/blocked"); }
  catch { return; }   // the daemon lamp reports the link; the last count stands
  if (!isNewest()) return;
  const n = blocked.operator_total | 0;
  // two routines' dropped fires are one thing to do, so one sentence
  const todo = new Set((blocked.rows || []).filter((r) => r.operator)
    .map((r) => r.waiting_on_you).filter(Boolean));
  paint("blocked-badge", n, n
    ? `${plural(n, "block")} only you can clear:\n· ${[...todo].join("\n· ")}` : "");
}

/** Wire both badges, once, at boot. */
export function initHeaderBadges() {
  subscribeQuestions(paintDecisions);
  const reads = newestRead();
  const readBlocked = () => paintBlocked(reads);
  readBlocked();
  setInterval(readBlocked, BLOCKED_MS);
  // No bus event says "a block appeared"; a reconnect means this tab may have slept through one.
  window.addEventListener("rsched-bus", (ev) => {
    if (ev.detail?.event === "reconnect") readBlocked();
  });
}
