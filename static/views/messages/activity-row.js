// One run in the activity feed: its headline, and — unfolded — its transcript, tailed while the run
// is live and read once when it has ended.

import { createTranscript } from "/static/components/transcript/transcript.js";
import { api } from "/static/data/api.js";
import { liveTail } from "/static/data/live-tail.js";
import { fmtDur, fmtNum, toDate } from "/static/lib/format.js";
import { outcomeLine } from "/static/lib/md.js";
import { TERMINAL } from "/static/lib/states.js";
import { chip, el, when } from "/static/lib/util.js";

export const isActive = (state) => !TERMINAL.has(state);

const tokens = (usage) => (usage && (usage.in || usage.out)
  ? `${fmtNum(usage.in || 0)}/${fmtNum(usage.out || 0)} tok` : "");

function duration(run) {
  const start = toDate(run.ts);
  if (!start) return "";
  const end = isActive(run.state) ? Date.now() : Date.parse(run.updated);
  return end >= start.getTime() ? fmtDur((end - start.getTime()) / 1000) : "";
}

/** The row for `run`: `{ node, update(run, name), dispose }`. `update` repaints the headline, `name`
 *  being the routine's display name, and leaves an unfolded transcript alone. */
export function activityRow(run, name) {
  const { run_id: runId, routine } = run;
  const stateChip = chip(run.state, run.state);
  const nameEl = el("span", { class: "rname" });
  const summaryEl = el("span", { class: "rsum" });
  const metaEl = el("span", { class: "rmeta" });
  const body = el("div", { class: "logbody", hidden: true });
  const head = el("div", { class: "rowhead", onclick: () => (transcript ? fold() : unfold()) },
    stateChip,
    el("div", { class: "rleft" }, el("div", { class: "rline1" }, nameEl, metaEl), summaryEl),
    el("div", { class: "rowright" },
      el("a", { class: "btn small", href: `#/run/${runId}`,
        onclick: (e) => e.stopPropagation(), title: "open the full run view" }, "open ↗"),
      el("span", { class: "caret" }, "▶")));
  const node = el("div", { class: "logrow" }, head, body);

  let state = run.state;
  let transcript = null, tail = null;      // both of the unfolded body

  function update(r, shownName) {
    ({ state } = r);
    stateChip.textContent = state;
    stateChip.className = `chip ${state}`;
    nameEl.textContent = shownName;
    const facts = [`${r.turn || 0} turns`, tokens(r.usage), duration(r)].filter(Boolean);
    metaEl.replaceChildren(when(r.ts), `  ·  ${facts.join("  ·  ")}`);
    // model prose, so it goes through the renderer that takes its markers off
    summaryEl.replaceChildren(outcomeLine(r.summary,
      isActive(state) ? "…in progress" : "(no summary)"));
    summaryEl.title = r.summary || "";
  }

  function unfold() {
    node.classList.add("open");
    body.hidden = false;
    const mine = createTranscript(body, { slug: routine, runId,
      fileUrl: (rel) => `/api/runs/${runId}/file?path=${encodeURIComponent(rel)}` });
    transcript = mine;
    if (isActive(state)) {
      tail = liveTail({
        page: (offset) => `/api/runs/${runId}/transcript?offset=${offset}`,
        events: (offset) => `/api/runs/${runId}/events?offset=${offset}`,
        onEvent: (ev) => transcript?.add(ev),
      });
    } else readOnce(mine);
  }

  /** Read an ended run's transcript into `mine`, unless the row was folded meanwhile — and perhaps
   *  unfolded again, which made another transcript with a read of its own. */
  async function readOnce(mine) {
    const stale = () => transcript !== mine;
    try {
      const { events } = await api(`/api/runs/${runId}/transcript`);
      if (stale()) return;
      if (!events.length) body.append(el("div", { class: "empty" },
        el("div", { class: "t" }, "empty transcript")));
      for (const ev of events) mine.add(ev);
    } catch (err) {
      if (!stale()) body.append(el("div", { class: "ev error" },
        `couldn't load transcript: ${err.message}`));
    }
  }

  function dispose() {
    transcript?.destroy();
    transcript = null;
    tail?.stop();
    tail = null;
  }

  function fold() {
    dispose();
    node.classList.remove("open");
    body.hidden = true;
    body.replaceChildren();
  }

  update(run, name);
  return { node, update, dispose };
}
