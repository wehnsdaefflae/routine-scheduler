// What the self-audit routine says about ITSELF on the Messages page: its last pass above the items,
// and its changelog below them.

import { md, summaryLine } from "/static/lib/md.js";
import { el, emptyState, when } from "/static/lib/util.js";

const shortCommit = (commit) => String(commit).slice(0, 8);

/** The header of an `/api/items` answer, as nodes: the last report, or why there is none. */
export function lastPass({ exists, routine, report, last_run: lastRun }) {
  if (!exists) {
    return [emptyState("◌", "The self-audit routine isn't set up yet",
      "Once it's created (it ships with the install, under the meta tag) and has run, its findings and decisions appear here beside your routines' summaries — together with any bug report a run files.")];
  }
  if (!report) {
    return [lastRun
      ? emptyState("▢", "No report from the last run",
          `The last run (${lastRun.state}) produced no report. Items known from the changelog and the report ledger are still listed below.`)
      : emptyState("◌", "Never ran",
          "The self-audit routine runs on its schedule (or hit ▶ run now on its page). To say something to its first run, queue a message on its page.")];
  }
  const facts = el("span", { class: "muted small" });
  if (report.since?.window) facts.append(`${report.since.window}  ·  `);
  if (report.generated) facts.append("generated ", when(report.generated));
  if (report.since?.commit) facts.append(`  ·  since ${shortCommit(report.since.commit)}`);
  return [el("h2", {}, `${routine} · last pass`), report.summary
    ? el("details", { class: "panel", open: true, "data-report-summary": "" },
        el("summary", {}, facts), md(report.summary, "md prose mt"))
    : el("div", { style: "margin-bottom:4px" }, facts)];
}

/** Every recorded change, folded, including the rows that name no item and so ride on no card; null
 *  when there is none. */
export function changelogFold(entries) {
  if (!entries?.length) return null;
  return el("details", { class: "mt" },
    el("summary", {}, el("strong", {}, `Changelog · ${entries.length} recorded changes`)),
    entries.map((c) => el("div", { class: "panel mt" },
      el("div", { class: "row spread" },
        el("strong", { class: "prose" }, summaryLine(c.summary || c.title, "(change)")),
        el("span", { class: "muted small" },
          c.ts ? when(c.ts) : null,
          c.commit ? ` · ${shortCommit(c.commit)}` : "")),
      c.detail ? md(c.detail, "md muted mt prose") : null)));
}
