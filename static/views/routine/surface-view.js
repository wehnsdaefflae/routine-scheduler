// The EFFECTIVE SURFACE: every dependency this routine's setup resolves to, the satisfied ones
// included, grouped by what put each one there — the setup check, unfiltered. It answers what no
// single settings panel can: which secrets and roots the routine really reaches, and which doc or
// util is the reason.
//
// It EDITS nothing. An unmet row leads to the panel that owns the value (remedies.js), so a change
// there must bring a fresh `refresh` here.

import { api } from "/static/data/api.js";
import { fixLine, severityMark } from "/static/views/routine/remedies.js";
import { plural } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";

/** What put a node on the surface: `doc:<slug>`, `util:<names>`, or "" for the routine's own config. */
function sourceKey({ source }) {
  if (source?.doc) return `doc:${source.doc}`;
  return source?.utils?.length ? `util:${source.utils.join(", ")}` : "";
}

function sourceLabel(key) {
  if (key.startsWith("doc:")) return ["from the conduct doc ", el("code", {}, key.slice(4))];
  if (key.startsWith("util:")) return ["declared by ", el("code", {}, key.slice(5))];
  return ["from this routine's own config"];
}

function row(node) {
  return el("tr", { class: `sev-${node.severity}`, "data-surface-row": node.id },
    el("td", {}, severityMark(node)),
    el("td", {}, el("code", {}, node.id)),
    el("td", { class: "muted" }, node.state || ""),
    // the fix answers the sentence above it, and most rows have none: no column of its own
    el("td", { class: "muted prose" }, node.why || "",
      node.effect ? el("div", { class: "faint small" }, node.effect) : null,
      fixLine(node)));
}

function summary(count, { blocks = 0, interrupts = 0, notes = 0 }) {
  return el("div", { class: "muted small" },
    `${plural(count, "resolved dependency", "resolved dependencies")} · `,
    el("b", {}, blocks ? `${blocks} will fail` : "nothing will fail"),
    interrupts ? ` · ${interrupts} will interrupt` : "",
    notes ? ` · ${plural(notes, "note")}` : "",
    el("div", { class: "faint" },
      "recomputed on every read — the library moves under a routine, so a stored answer "
      + "would be stale the first time somebody ran write_util."));
}

/** The nodes grouped by source, the routine's own config last: a reader asking "why does it hold
 *  this?" is looking for a doc or a util. */
function groups(nodes) {
  const bySource = new Map();
  for (const n of nodes) {
    const key = sourceKey(n);
    if (!bySource.has(key)) bySource.set(key, []);
    bySource.get(key).push(n);
  }
  return [...bySource].sort(([a], [b]) => (a ? 0 : 1) - (b ? 0 : 1)).flatMap(([key, rows]) => [
    el("div", { class: "surface-group-head" }, ...sourceLabel(key)),
    el("div", { class: "tablewrap" },
      el("table", { class: "list stack surface-table" }, el("tbody", {}, ...rows.map(row))))]);
}

/** Render into `host`; `surface` is the read the page has already made. Returns `{ refresh }`:
 *  `refresh(data)` paints a later shared read, and without one reads the endpoint itself. */
export function surfaceView(host, slug, surface = null) {
  const body = el("div", { "data-surface-view": "" });
  host.append(body);
  const reads = newestRead();

  function paint(data) {
    const nodes = data.nodes || [];
    body.replaceChildren(...(nodes.length
      ? [summary(nodes.length, data.verdict || {}), ...groups(nodes)]
      : [el("div", { class: "faint small" },
          "nothing resolves yet — this routine holds no conduct doc, rule or reserved util that "
          + "declares a dependency.")]));
  }

  async function refresh(data = null) {
    const isNewest = reads.begin();
    let next = data;
    try { next ||= await api(`/api/routines/${slug}/surface`); }
    catch {
      if (isNewest()) body.replaceChildren(el("div", { class: "faint small" }, "surface unavailable"));
      return;
    }
    if (isNewest()) paint(next);
  }
  refresh(surface);
  return { refresh };
}
