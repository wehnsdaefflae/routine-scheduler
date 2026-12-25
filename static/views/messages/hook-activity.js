// The hook stream on the Messages page: every row by whom it concerns, the one-shots still armed, and
// what was spoken into runs in the last day. One read of `/api/hook-activity` feeds all three, being
// one fold of one file (readmodels/hook_activity.py).
//
// It refreshes on its own timer and on `run_finished` alone: that is when an injection's row stops
// changing and a one-shot is consumed, and no other event moves anything here. Each section is drawn
// when it is empty too, because an absent panel and a quiet one look alike.

import { api } from "/static/data/api.js";
import { fmtStamp, plural } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

const REFRESH_MS = 60_000;
const HORIZON_H = 24;
const SINCE_H = 24;

/** A section's own empty line: a class of the panel's, not the page-level empty state. */
const quiet = (text) => el("div", { class: "hookact-quiet" }, `◌ ${text}`);

function fireRow(r) {
  return el("div", { class: "hookact-row hookact-fire" },
    el("span", { class: "hookact-when" }, fmtStamp(r.fires_at)),
    r.routine
      ? el("a", { href: `#/routine/${r.routine}` }, r.routine)
      : el("span", { class: "faint" }, "an unnamed routine"),
    r.overdue ? el("span", { class: "chip bare hookact-overdue",
      title: "its instant has passed and the daemon has not consumed it yet" }, "overdue") : null,
    el("span", { class: "small" }, r.reason || ""),
    r.requested_by
      ? el("span", { class: "faint small" }, ` armed by ${r.requested_by}`)
      : null);
}

/** One message spoken into a run. A message's `via` is the policy that delivered it, one of a closed
 *  set, so it is shown in the words the server has for it (`who`) and never as the raw value;
 *  `person` is the server's answer too. */
function deliveryRow(r) {
  const who = el("span", { class: "hookact-who" }, r.who);
  if (r.person) who.classList.add("hookact-person");
  return el("div", { class: "hookact-row hookact-delivery" },
    el("span", { class: "hookact-when" }, fmtStamp(r.ts)),
    r.run_id
      ? el("a", { href: `#/run/${r.run_id}`, title: r.run_id }, r.routine || r.run_id)
      : el("span", { class: "faint" }, "a run that is gone"),
    r.turn ? el("span", { class: "faint small" }, `turn ${r.turn}`) : null,
    who,
    el("span", { class: "small" }, r.text || ""),
    r.undelivered
      ? el("span", { class: "chip bare hookact-undelivered" }, r.undelivered_note)
      : null);
}

/** One recipient's share of the stream: how many rows, of which sources, and when the newest landed.
 *  A queue a PERSON drains is marked as one, and a recipient that is gone gets no link, since the page
 *  it would name does not exist. */
function streamRow(r) {
  const sources = Object.entries(r.sources || {})
    .map(([source, n]) => `${source} ${n}`).join("  ·  ");
  return el("div", { class: "hookact-row hookact-stream" },
    el("span", { class: "hookact-when" }, fmtStamp(r.newest)),
    r.queue
      ? el("span", { class: "chip bare hookact-queue",
          title: "not a routine — a queue someone has to drain" }, r.recipient)
      : r.band === "gone"
        ? el("span", { class: "hookact-goneto" }, r.recipient)
        : el("a", { href: `#/routine/${r.recipient}` }, r.recipient),
    el("span", { class: "hookact-count" }, `${r.rows}`),
    el("span", { class: "faint small" }, sources));
}

// The recipients in three bands, each answering its own question: what waits for me, where the live
// traffic is, and what is history. `[name, heading, what its counts say]`.
const BANDS = [
  ["queue", "Waiting for you",
    (b) => `${b.rows} rows in ${plural(b.recipients, "queue")} — `
      + "nobody but a person drains these"],
  ["live", "The routines you run",
    (b) => `${b.rows} rows across ${plural(b.recipients, "routine")} this instance still holds`],
  ["gone", "Recipients that are gone",
    (b) => `${b.rows} rows for ${plural(b.recipients, "recipient")} the fleet no longer has`],
];

const GONE_WHY = "a retired routine or a finished conversation — nothing will ever read these "
  + "rows, and they are kept because the stream is append-only";

/** One band as a disclosure. The gone one starts folded: it is the longest and asks for nothing. */
function bandSection([name, heading, describe], rows, counts) {
  const gone = name === "gone";
  return el("details", { class: "hookact-band", "data-band": name, open: !gone },
    el("summary", { title: gone ? GONE_WHY : null },
      el("span", { class: "hookact-bandname" }, heading),
      el("span", { class: "faint small" }, describe(counts))),
    el("div", { class: "hookact-bandrows" }, rows.map(streamRow)));
}

/** How much of the stream the fold placed: short of the total, some row's recipient is unknown. */
function coverageLine({ covered, total }) {
  return el("div", { class: "hookact-coverage faint small" }, covered === total
    ? `${total} rows, all attributed`
    : `${covered} of ${total} rows attributed — ${total - covered} the fold did not place`);
}

/** The whole stream by recipient; a band that holds nobody is left out. */
function wholeStream(whole) {
  if (!whole.rows.length) {
    return quiet("the stream is empty — no hook has been written on this instance yet");
  }
  return el("div", {}, coverageLine(whole), BANDS.map((band) => {
    const rows = whole.rows.filter((r) => r.band === band[0]);
    return rows.length ? bandSection(band, rows, whole.bands[band[0]]) : null;
  }));
}

/** The panel: `{ node, start, dispose }`. `start()` reads once and arms the refreshes. */
export function hookActivityPanel() {
  const fires = el("div", { class: "hookact-fires" });
  const spoken = el("div", { class: "hookact-spoken" });
  const stream = el("div", { class: "hookact-streamrows" });
  const node = el("details", { class: "panel mt hookact-panel", open: true },
    el("summary", {}, "hook activity — the whole stream, what fires next, and who spoke"),
    el("div", { class: "hookact-sub" },
      "one read of the hook stream: every row by whom it concerns, the one-shots still armed, "
      + "and the last day's mid-run injections and run-tree hand-backs"),
    el("h3", { class: "hookact-head" }, "The whole stream, by recipient"), stream,
    el("h3", { class: "hookact-head" }, "Fires next"), fires,
    el("h3", { class: "hookact-head" }, "Spoken into runs"), spoken);

  let timer = null, inflight = false, disposed = false;

  function paint(d) {
    stream.replaceChildren(wholeStream(d.whole_stream));
    fires.replaceChildren(d.next_fires.length
      ? el("div", {}, d.next_fires.map(fireRow))
      : quiet(`nothing armed — no one-shot fires in the next ${d.horizon_h} hours`));
    spoken.replaceChildren(d.deliveries.length
      ? el("div", {}, d.deliveries.map(deliveryRow))
      : quiet(`nobody spoke — no injection or run-tree hook in the last ${d.since_h} hours`));
  }

  async function load() {
    if (inflight || disposed) return;
    inflight = true;
    try {
      paint(await api(`/api/hook-activity?horizon_h=${HORIZON_H}&since_h=${SINCE_H}`));
    } catch {
      // the page stands without this reading; what is already painted stays
      if (!fires.firstChild) fires.replaceChildren(el("div", { class: "faint small" },
        "the hook stream could not be read"));
    } finally { inflight = false; }
  }

  const onBus = (e) => { if (e?.detail?.event === "run_finished") load(); };

  return {
    node,
    start() {
      window.addEventListener("rsched-bus", onBus);
      timer = setInterval(load, REFRESH_MS);
      load();
    },
    dispose() {
      disposed = true;
      window.removeEventListener("rsched-bus", onBus);
      clearInterval(timer);
    },
  };
}
