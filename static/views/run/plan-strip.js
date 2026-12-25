// The WORKING PLAN strip: the decomposition a run keeps for itself (`state/plan.md`), the same text
// the engine puts in its prompt. Read by run id, so it serves a routine's run, a conversation's and a
// detached task's alike; a run that keeps no plan shows nothing.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { md } from "/static/lib/md.js";
import { el } from "/static/lib/util.js";

/** The strip, read at once: `{ node, refresh(), stop() }`. */
export function createPlanStrip(runId) {
  const body = el("div", { class: "plan-body" });
  const strip = el("details", { class: "plan-strip", open: true, hidden: true },
    el("summary", { class: "small" }, "working plan"), body);
  const reads = newestRead();
  let shown = null;

  async function refresh() {
    const isNewest = reads.begin();
    let plan;
    try { ({ plan } = await api(`/api/runs/${runId}/plan`)); }
    catch { return; }   // the plan last read stands
    if (!isNewest() || plan === shown) return;
    shown = plan;
    strip.hidden = !plan;
    body.replaceChildren(...(plan ? [md(plan)] : []));
  }

  refresh();
  return { node: el("div", {}, strip), refresh, stop: reads.dispose };
}
