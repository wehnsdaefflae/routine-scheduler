// WHAT THIS RUN PRODUCED — the run rail's `deliverables` card: one link per file the ENGINE
// collected at the close-out, never a list the model declared (src/rsched/engine/finish/deliverables.py
// decides it, status.json carries it, /api/runs/<id> serves it).
//
// Why a module of its own: static/views/run/page.js is frozen at its size-ratchet ceiling, so the run
// page's rail composes itself in views/run/rail.js, and a section that needs the run detail
// either waits for the view to hand it over — a line run/page.js has no room for — or reads it itself.
// This reads it itself, the way views/run/prompt-segbar.js and components/rail/file-activity.js do.
//
// LAZY, like `prompt`, `oversight`, `jobs` and `scripts`: a LIVE run has no answer yet (the
// collection happens at the close-out) and a run recorded before the collection has none either,
// and neither gains a caption — tests/ui/test_finish_line.py pins the rail's caption list
// exactly, and an always-present empty card teaches a reader to skip the one place the run's
// output is named.
//
// A row's kind is the engine's word for WHERE it came from, and `outside` is the one a reader
// must be told rather than left to infer from a path: a file written outside the routine's own
// folder says so. The file itself is fetched WITH the auth header and handed to the browser from
// a blob URL — an <a href> cannot carry Authorization — which is the idiom
// components/rail/file-activity.js established for exactly these paths.

import { api, apiBlobUrl } from "/static/data/api.js";
import { newTabHref } from "/static/components/files/blob-tab.js";
import { el } from "/static/lib/util.js";

//: The engine's `kind` vocabulary, as a reader reads it. A kind this does not know renders as
//: itself rather than as nothing, so a widened collector cannot silently lose a row's provenance.
const KINDS = {
  artifact: "",
  handback: "handed back by a child run",
  "run-file": "written in the run's own folder",
  outside: "written outside its own folder",
};

/** A byte count as a reader reads it — engine/deliverables.human_size's counterpart. */
export function sizeLabel(size) {
  const n = Number(size) || 0;
  if (n < 1024) return `${n} B`;
  let v = n / 1024;
  for (const unit of ["KB", "MB", "GB"]) {
    if (v < 1024 || unit === "GB") return `${v.toFixed(1)} ${unit}`;
    v /= 1024;
  }
  return `${v.toFixed(1)} GB`;
}

/**
 * Open one deliverable of `runId` in a new tab. Fetched WITH the auth header and handed over as a
 * blob URL (an <a href> cannot carry Authorization). A refusal is said in `ops`, where the click
 * happened, never as a dead tab: a path outside the routine's served roots answers 400, and the
 * run's own util may have moved a file between the paint and the click.
 */
async function openDeliverable(runId, path, ops) {
  try {
    const { url, type } = await apiBlobUrl(
      `/api/runs/${runId}/file?path=${encodeURIComponent(path)}`);
    const name = path.split("/").pop();
    const tab = newTabHref(url, type, name);
    const a = el("a", { href: tab.href, target: "_blank" });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => { URL.revokeObjectURL(url); tab?.revoke(); }, 60_000);
  } catch (err) {
    const prev = ops.textContent;
    ops.textContent = err.status === 400 ? "outside served scope" : "unavailable";
    setTimeout(() => { ops.textContent = prev; }, 4000);
  }
}

/** The card's rows, or null when the run produced nothing — and so still no caption. */
function deliverableRows(rows, runId) {
  const list = (rows || []).filter((r) => r && r.path);
  if (!list.length) return null;
  const box = el("div", { class: "deliverables", "data-deliverables": String(list.length) });
  for (const row of list) {
    const kind = String(row.kind || "");
    const note = kind in KINDS ? KINDS[kind] : kind;
    // the size beside the name; how it was made rides the tooltip, unless it is a WARNING
    const ops = el("span", { class: "dlv-meta" },
      [sizeLabel(row.size), kind === "outside" ? note : ""].filter(Boolean).join(", "));
    // LRM sentinels, as the files card uses: the path renders rtl so a long one truncates LEFT,
    // where the filename end is the informative part.
    box.append(el("div", { class: `dlv-row${kind === "outside" ? " dlv-outside" : ""}`,
                           "data-dlv-kind": kind, title: `${row.path}\n${note}` },
      el("span", { class: "dlv-path" }, "\u200e" + row.path + "\u200e"),
      ops,
      el("button", { class: "dlv-open", title: "open in a new tab",
                     onclick: () => openDeliverable(runId, row.path, ops) }, "\u29c9")));
  }
  return box;
}

/**
 * Add the `deliverables` rail section for a run that HAS produced something, and keep it
 * current while the run is live (the list appears when the run ends). Adds nothing at all
 * otherwise. Returns the poller's stop(), so a view that tears the rail down can end it; the
 * poller is self-defending either way — it stops as soon as its own node has left the document,
 * the guard every rail poller here carries.
 */
export function mountDeliverables(rail, { runId, isLive, host }) {
  // The body is parked in the rail's HOST straight away, hidden and captionless, and `rail.add`
  // later MOVES it under its own caption. That is what makes `isConnected` a true liveness
  // signal from the first tick: a body that only entered the document once there was data would
  // read as "still connected" forever for a run that never produces any, and the poller would
  // outlive the view (`isLive` reads a variable frozen at teardown, so it cannot stop anything).
  const body = el("div", { hidden: true });
  host.append(body);
  let stopped = false;
  let timer = null;
  let added = false;
  let finalRead = false;   // the one read taken after the run ended (see poll)
  const POLL_MS = 3000;

  async function refresh() {
    // BEFORE the request, not after it: the only thing that stops this poller is its own node
    // leaving the document, so a connectivity check on the ANSWER has already asked for a run
    // nobody is looking at.
    if (stopped || !body.isConnected) return;
    let detail;
    try { detail = await api(`/api/runs/${runId}`); }
    catch { return; }                  // transient: keep what is painted rather than blanking it
    if (stopped || !body.isConnected) return;
    const rows = deliverableRows(detail.deliverables, runId);
    if (!rows) return;                 // nothing produced yet — and so still no caption
    body.replaceChildren(rows);
    if (!added) { rail.add("deliverables", body); rail.lead("deliverables"); added = true; }
  }

  // ONE read AFTER the run has ended, which is the read that finds anything at all: the list is
  // collected at the close-out, so a poller that stopped the moment `isLive()` turned false
  // would race the very write it is waiting for and leave a finished run's card missing until
  // the page was reloaded. A run that ended before the page opened is served by the first
  // refresh and polls no further.
  function poll() {
    if (timer) clearTimeout(timer);
    timer = null;
    if (stopped || !body.isConnected) return;
    const live = Boolean(isLive && isLive());
    if (!live && (finalRead || added)) return;
    timer = setTimeout(async () => {
      if (stopped || !body.isConnected) return;
      if (!(isLive && isLive())) finalRead = true;
      await refresh();
      poll();
    }, POLL_MS);
  }

  refresh().then(poll);
  return { stop() {
    stopped = true;
    if (timer) clearTimeout(timer);
    timer = null;
  } };
}

/**
 * What a FINISHED run produced, on a surface that already holds its record — the Messages page's
 * summary card. The same rows as the rail's card under a `produced` caption; null when nothing.
 */
export function producedSection(rows, runId) {
  const box = deliverableRows(rows, runId);
  return box ? el("div", { class: "mt" }, el("div", { class: "faint small" }, "produced"), box) : null;
}

/** The COMPACT register for a routine's last-run cell: up to three names, each opening its file,
 * and the rest counted on a link to the run page, where the whole list is. Null when nothing. */
export function producedCompact(run) {
  const list = (run?.deliverables || []).filter((r) => r && r.path);
  if (!list.length) return null;
  const SHOWN = 3;
  const line = el("div", { class: "faint small", "data-deliverables": String(list.length) },
    "produced ");
  list.slice(0, SHOWN).forEach((row, i) => {
    const name = el("button", { class: "dlv-name", title: `${row.path} · ${sizeLabel(row.size)}`,
                                onclick: () => openDeliverable(run.run_id, row.path, name) },
      row.path.split("/").pop());
    line.append(i ? " · " : "", name);
  });
  if (list.length > SHOWN) {
    line.append(" · ", el("a", { href: `#/run/${run.run_id}` }, `+${list.length - SHOWN} more`));
  }
  return line;
}
