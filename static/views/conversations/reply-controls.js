// The buttons a REPLY bubble carries, each naming the reply by its turn. ⑂ branch is a labelled control
// in the footer, always visible: an offer to take the work further. ⟲ and ⚑ are quiet corner glyphs:
// remedies for a reply that went wrong. What each does is reply-acts.js's. A control whose callback is
// absent, or whose reply has no turn, is null.

import { el } from "/static/lib/util.js";

/** ⑂ — a reply is a clean turn boundary, so the reply itself is the fork point. */
export function branchFromHere(turn, onBranch) {
  if (!onBranch || !Number.isInteger(turn)) return null;
  return el("button", { class: "branch-from", "data-branch-turn": String(turn),
    title: `branch the conversation from here (turn ${turn}) — the new one inherits `
         + "everything up to and including this reply; this one is untouched",
    onclick: () => onBranch(turn) }, "⑂ branch");
}

/** ⟲ — everything after this reply is archived. */
export function rewindBtn(turn, onRewind) {
  if (!onRewind || !Number.isInteger(turn)) return null;
  return el("button", { class: "rewind-msg", "data-rewind-turn": String(turn),
    title: `rewind the conversation to here (turn ${turn}) — everything after this reply is `
         + "archived (reversible) and the conversation re-opens live from this point",
    onclick: () => onRewind(turn) }, "⟲");
}

/** ⚑ — on every reply, the engine's own failure replies included: a refusal can end as one. Such a
 *  reply ran no turn of its own, so its timestamp goes along to name it. */
export function flagBtn(ev, onFlag) {
  if (!onFlag || !Number.isInteger(ev.turns)) return null;
  return el("button", { class: "flag-msg", "data-flag-turn": String(ev.turns),
    title: "flag this reply as a refusal — it and every reply after it are discarded, your "
         + "message is re-sent, and the conversation's uncensored model answers it and "
         + "carries the conversation from here",
    onclick: () => onFlag({ turn: ev.turns, ts: ev.ts || "" }) }, "⚑");
}
