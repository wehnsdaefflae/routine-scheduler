// The child runs of a run page: a tab per direct child beside "main", and the transcript of the one
// being read. A child has no live stream of its own; its transcript is read page by page. Which one is
// open is in the URL (`?sub=N`), so a link reopens it.

import { api } from "/static/data/api.js";
import { createTranscript } from "/static/components/transcript/transcript.js";
import { pollWhileLive } from "/static/lib/poll.js";
import { setQuery } from "/static/lib/router.js";
import { el } from "/static/lib/util.js";

const POLL_MS = 3000;

/** The tab an address names: `wanted` itself, or for a NESTED child ("2/1", from a search hit) the
 *  direct child it lives under; null when the run has neither. */
function tabFor(wanted, numbers) {
  const known = numbers.map(String);
  const hit = [String(wanted ?? ""), String(wanted ?? "").split("/")[0]].find((s) => known.includes(s));
  return hit === undefined ? null : Number(hit);
}

/**
 * `{ bar, box, open(numbers, wanted), add(n, label), selected(), stop() }`. `open` takes the children
 * the run already has and the address to start on; `selected()` is null while "main" is read.
 * `transcript` is what every transcript of this run is given (transcript.js), `onSelect()` follows a
 * change of tab, `onGrow()` rows that arrived in the open one.
 */
export function createChildTabs(runId, { transcript: options, onSelect, onGrow }) {
  const bar = el("div", { class: "subbar", hidden: true });
  const box = el("div", { class: "mt", hidden: true });
  const labels = new Map();   // child number -> its tab's name
  let selected = null;
  let release = () => {};     // ends the open transcript: its reads and its object URLs

  function renderBar() {
    bar.hidden = !labels.size;
    if (bar.hidden) return;
    const tab = (n, text) => el("button", { class: `btn small ${selected === n ? "primary" : ""}`,
      onclick: () => {
        if (selected === n) return;
        setQuery({ sub: n == null ? "" : String(n), offset: "" });
        show(n);
      } }, text);
    bar.replaceChildren(el("span", { class: "faint small" }, "transcript:"), tab(null, "main"),
      ...[...labels].sort(([a], [b]) => a - b).map(([n, label]) => tab(n, `#${n} ${label}`)));
  }

  /** Read child `n` into a host of its own, so a page landing after a change of tab has nowhere to go. */
  function mount(n) {
    const host = el("div", {});
    box.replaceChildren(host);
    const transcript = createTranscript(host, { ...options, sub: n,
      loadSub: (nested, offset) =>
        api(`/api/runs/${runId}/transcript?sub=${n}/${nested}&offset=${offset}`) });
    let offset = 0;
    const poll = pollWhileLive(host, async (mayPaint) => {
      const page = await api(`/api/runs/${runId}/transcript?sub=${n}&offset=${offset}`);
      if (!mayPaint()) return;
      offset = page.offset;
      for (const ev of page.events) transcript.add(ev);
      if (page.events.length) onGrow();
    }, { isLive: options.isLive, everyMs: POLL_MS });
    release = () => { poll.stop(); transcript.destroy(); };
  }

  function show(n) {
    release();
    release = () => {};
    selected = n;
    renderBar();
    box.hidden = n == null;
    if (n != null) mount(n);
    onSelect();
  }

  return {
    bar, box,
    open(numbers, wanted) {
      for (const n of numbers) labels.set(n, `sub ${n}`);
      show(tabFor(wanted, numbers));
    },
    add(n, label) {
      if (labels.has(n) && (!label || labels.get(n) === label)) return;
      labels.set(n, label || labels.get(n) || `sub ${n}`);
      renderBar();
    },
    selected: () => selected,
    stop() { release(); },
  };
}
