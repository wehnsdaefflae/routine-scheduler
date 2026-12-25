// How the routine list is ordered and filtered: what each sort key and each state chip MEANS. Which of
// them is chosen is the list's controls' (list-controls.js).

import { WORKING } from "/static/lib/states.js";

const tokensOf = (r) => (r.last_run?.usage?.in || 0) + (r.last_run?.usage?.out || 0);

/** The sort keys: what the menu calls each, the value it compares, and whether it naturally starts
 *  with the largest. */
export const SORT_KEYS = {
  activity: { label: "recent activity", value: (r) => r.last_run?.ts || "", descending: true },
  name: { label: "name", value: (r) => (r.name || r.slug).toLowerCase() },
  next: { label: "next run", value: (r) => r.next_fire || "9999" },
  state: { label: "state", value: (r) => r.active_state || (r.last_run?.state ?? "zz") },
  cost: { label: "last cost", value: (r) => r.last_run?.usage?.cost || 0, descending: true },
  tokens: { label: "last tokens", value: tokensOf, descending: true },
  turns: { label: "last turns", value: (r) => r.last_run?.turns || 0, descending: true },
  duration: { label: "last duration", value: (r) => r.last_run?.elapsed_s || 0, descending: true },
  questions: { label: "open questions", value: (r) => r.open_questions || 0, descending: true },
};

/** The state chips. FINISHED and DISABLED never overlap: a routine that reached its finish line is not
 *  one a person switched off. */
export const STATE_BUCKETS = {
  active: (r) => WORKING.has(r.active_state),
  waiting: (r) => r.active_state === "waiting_user" || (r.open_questions || 0) > 0,
  ok: (r) => !r.active_state && r.last_run?.state === "finished",
  failed: (r) => !r.active_state && ["failed", "aborted"].includes(r.last_run?.state),
  finished: (r) => r.retired,
  disabled: (r) => !r.enabled && !r.retired,
};

/** Does this routine pass the chosen state chips (any of them) and the lowercased search text? */
export function matches(routine, { states, search }) {
  if (states.size && ![...states].some((s) => STATE_BUCKETS[s]?.(routine))) return false;
  if (!search) return true;
  return `${routine.name} ${routine.slug} ${routine.description} ${(routine.tags || []).join(" ")}`
    .toLowerCase().includes(search);
}

/** Does this sort run largest first? `direction` ("asc" | "desc") overrides the key's natural one. */
export function isDescending({ key, direction }) {
  return direction ? direction === "desc" : Boolean(SORT_KEYS[key]?.descending);
}

/** The routines in the chosen order; an unknown key falls back to recent activity. */
export function ordered(routines, { key, direction }) {
  const known = SORT_KEYS[key] ? key : "activity";
  const { value } = SORT_KEYS[known];
  const sign = isDescending({ key: known, direction }) ? -1 : 1;
  return [...routines].sort((a, b) => {
    const va = value(a), vb = value(b);
    return sign * (typeof va === "string" ? va.localeCompare(vb) : va - vb);
  });
}
