// The messages a person sent to this run that no run has read yet. A run reads its inbox between two
// steps, so one held inside a long step reads nothing, and only this strip says so. Nothing unread
// draws nothing: once read, a message stands in the transcript.

import { clampedBody } from "/static/components/ui/clamped-body.js";
import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { el, when } from "/static/lib/util.js";

const LIVE = "The run reads it between two steps. It is not lost if the run ends or is aborted first: "
  + "the next run reads it when it starts.";
const ENDED = "This run ended without reading it. It is not lost: the next run reads it when it starts.";

/** The strip, read at once: `{ node, refresh(), setEnded(ended), stop() }`. */
export function createUnreadStrip(runId) {
  const node = el("div", { class: "unread-strip", "data-unread": "", hidden: true });
  const reads = newestRead();
  let unread = [], ended = false;

  function row(m) {
    const { node: text, toggle } = clampedBody(m.text, "msg-text");
    return el("div", { class: "unread-row" },
      el("div", { class: "row small" }, el("span", { class: "unread-label" }, "waiting — not read yet"),
        m.ts ? when(m.ts, { mode: "rel" }) : null, toggle), text);
  }

  function draw() {
    node.hidden = !unread.length;
    node.replaceChildren(...(unread.length
      ? [...unread.map(row), el("div", { class: "muted small" }, ended ? ENDED : LIVE)] : []));
  }

  async function refresh() {
    const isNewest = reads.begin();
    let next;
    try { next = (await api(`/api/runs/${runId}/unread`)).unread; }
    catch { return; }   // what was last read stands
    if (!isNewest() || JSON.stringify(next) === JSON.stringify(unread)) return;
    unread = next;
    draw();
  }

  refresh();
  return { node, refresh, stop: reads.dispose,
    setEnded(now) {
      if (now === ended) return;
      ended = now;
      draw();
    } };
}
