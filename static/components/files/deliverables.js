// What a run PRODUCED: the files the engine collected at its close-out
// (engine/finish/deliverables.py, served on the run's record), never a list the model declared — as
// the run rail's card, on the Messages page's summary card, and in a routine's last-run cell.

import { openFile } from "/static/components/files/blob-tab.js";
import { api } from "/static/data/api.js";
import { pollWhileLive } from "/static/lib/poll.js";
import { el } from "/static/lib/util.js";

// The engine's words for WHERE a file came from. One not listed shows as itself, so a widened
// collector loses no row's provenance.
const KINDS = {
  artifact: "",
  handback: "handed back by a child run",
  "run-file": "written in the run's own folder",
  outside: "written outside its own folder",
};

const POLL_MS = 3000;
const NAMES_SHOWN = 3;

const basename = (path) => path.split("/").pop();
const produced = (rows) => (rows || []).filter((r) => r?.path);

/** A byte count as engine/finish/deliverables.py `human_size` prints it. */
function sizeLabel(size) {
  let v = Number(size) || 0;
  if (v < 1024) return `${v} B`;
  for (const unit of ["KB", "MB"]) {
    v /= 1024;
    if (v < 1024) return `${v.toFixed(1)} ${unit}`;
  }
  return `${(v / 1024).toFixed(1)} GB`;
}

const openDeliverable = (runId, path, said) =>
  openFile(`/api/runs/${runId}/file?path=${encodeURIComponent(path)}`, basename(path), said);

/** One row per file, or null when the run produced nothing — and so gets no caption either. */
function deliverableRows(rows, runId) {
  const list = produced(rows);
  if (!list.length) return null;
  return el("div", { class: "deliverables", "data-deliverables": String(list.length) },
    list.map((row) => {
      const kind = String(row.kind || "");
      const note = kind in KINDS ? KINDS[kind] : kind;
      // How a file was made rides the tooltip; only `outside` is a warning, said on the row.
      const outside = kind === "outside";
      const meta = el("span", { class: "dlv-meta" },
        sizeLabel(row.size) + (outside ? `, ${note}` : ""));
      return el("div", { class: `dlv-row${outside ? " dlv-outside" : ""}`,
                         "data-dlv-kind": kind, title: `${row.path}\n${note}` },
        // The path is laid out rtl so a long one truncates LEFT, keeping the file name; the marks
        // hold its leading and trailing slashes in place.
        el("span", { class: "dlv-path" }, `\u200e${row.path}\u200e`),
        meta,
        el("button", { class: "dlv-open", title: "open in a new tab",
                       onclick: () => openDeliverable(runId, row.path, meta) }, "\u29c9"));
    }));
}

/** Add the `deliverables` section to a run's rail once the run HAS produced something. The list is
 *  collected at the close-out, so it is read until it is found, and once more after the run ended. */
export function mountDeliverables(rail, { runId, isLive, host }) {
  // Parked in the rail's host, hidden, until there is data (`rail.add` moves it under its caption):
  // a body outside the document would leave the poller nothing to tell it the page is gone.
  const body = el("div", { hidden: true });
  host.append(body);
  let added = false;
  return pollWhileLive(body, async (mayPaint) => {
    const detail = await api(`/api/runs/${runId}`);
    const rows = mayPaint() && deliverableRows(detail.deliverables, runId);
    if (!rows) return;
    body.replaceChildren(rows);
    if (added) return;
    added = true;
    rail.add("deliverables", body);
    rail.lead("deliverables");
  }, { isLive, everyMs: POLL_MS, wantsLast: () => !added });
}

/** What a finished run produced, for a surface that already holds its record; null when nothing. */
export function producedSection(rows, runId) {
  const box = deliverableRows(rows, runId);
  return box ? el("div", { class: "mt" }, el("div", { class: "faint small" }, "produced"), box) : null;
}

/** One line for a routine's last-run cell: the first names, each opening its file, and the rest
 *  counted on a link to the run. Null when the run produced nothing. */
export function producedCompact(run) {
  const list = produced(run?.deliverables);
  if (!list.length) return null;
  const line = el("div", { class: "faint small", "data-deliverables": String(list.length) },
    "produced ");
  list.slice(0, NAMES_SHOWN).forEach((row, i) => {
    const name = el("button", { class: "dlv-name", title: `${row.path} · ${sizeLabel(row.size)}`,
                                onclick: () => openDeliverable(run.run_id, row.path, name) },
      basename(row.path));
    line.append(i ? " · " : "", name);
  });
  if (list.length > NAMES_SHOWN) {
    line.append(" · ",
      el("a", { href: `#/run/${run.run_id}` }, `+${list.length - NAMES_SHOWN} more`));
  }
  return line;
}
