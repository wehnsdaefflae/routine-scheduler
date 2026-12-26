// The tree of a run's child runs, nested as they started one another: each row its state, its mode,
// its workflow and how much of its turn budget is spent, linked to the parent turn that started it.
// The server walks it off the disk (/api/runs/<id>/tree).

import { api } from "/static/data/api.js";
import { pollWhileLive } from "/static/lib/poll.js";
import { el } from "/static/lib/util.js";
import { turnRow } from "/static/components/rail/turn-row.js";

const POLL_MS = 3000;
const POKE_MS = 1500;
const BUDGET_WARN = 0.85;

const STATE_ICON = { running: "◐", ok: "●", partial: "◑", failed: "✕", aborted: "⊘" };
// An oversight child points UP: it reports on the run that started it, not for it.
const MODE_ICON = { sequential: "→", parallel: "⇉", oversight: "↑" };

/** The turns a child has used, as a meter against its budget where it has one. */
function turnMeter(n) {
  const used = n.turns || 0;
  const budget = n.budget?.turns > 0 ? n.budget.turns : 0;
  const said = (text) => el("span", { class: "sr-turns faint small" }, text);
  if (!budget) return [said(`${used}t`)];
  const share = Math.min(1, used / budget);
  const cls = used > budget ? "over" : share >= BUDGET_WARN ? "warn" : "";
  return [
    el("span", { class: "sr-meter", title: `${used} / ${budget} turns` },
      el("span", { class: `sr-bar ${cls}`, style: `width:${Math.round(share * 100)}%` })),
    said(`${used}/${budget}`)];
}

function childNode(n, turnHref) {
  const state = n.state || "running";
  const summary = n.summary || "";
  const row = turnRow({ class: `sr-row sr-s-${state}`, title: summary },
    { turn: n.start_turn, turnHref,
      linkTitle: `${summary}\ngo to turn ${n.start_turn}, where this child was started`.trim() },
    el("span", { class: "sr-icon", title: state }, STATE_ICON[state] || "○"),
    el("span", { class: `sr-mode sr-${n.mode}`, title: `${n.mode} child` }, MODE_ICON[n.mode] || "•"),
    el("span", { class: "sr-label" }, `${n.n}. ${n.label || "(child)"}`),
    n.workflow ? el("span", { class: "sr-wf faint small" }, n.workflow) : null,
    turnMeter(n));
  return el("div", { class: "sr-node" }, row,
    n.children?.length
      ? el("div", { class: "sr-children" }, n.children.map((c) => childNode(c, turnHref))) : null);
}

/** The tree in `container`, read every few seconds while `isLive()`. `refresh()` reads now; `poke()`
 *  is for the live tail, which replays a whole transcript on opening: one read for each burst. After
 *  `stop()` nothing asks again. Without `turnHref` the rows are not links. */
export function createSubRunTree(container, { treeUrl, isLive, turnHref }) {
  const box = el("div", { class: "subruntree" });
  container.append(box);
  const say = (text) => box.replaceChildren(el("div", { class: "faint small" }, text));
  let loaded = false;
  let pokeTimer = null;

  const poll = pollWhileLive(box, async (mayPaint) => {
    let tree;
    try { tree = (await api(treeUrl)).tree || []; }
    catch (err) {
      // a failed FIRST read must not look like "no children"; a later one keeps what is painted
      if (mayPaint() && !loaded) say(`child run tree unavailable — ${err.message}`);
      return;
    }
    if (!mayPaint()) return;
    loaded = true;
    if (tree.length) box.replaceChildren(...tree.map((n) => childNode(n, turnHref)));
    else say("no child runs yet — each appears here as the run starts it");
  }, { isLive, everyMs: POLL_MS, wantsLast: () => false });

  return {
    refresh: poll.refresh,
    poke() {
      pokeTimer ??= setTimeout(() => { pokeTimer = null; poll.refresh(); }, POKE_MS);
    },
    stop() { clearTimeout(pokeTimer); poll.stop(); },
  };
}
