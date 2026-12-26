// What every section of the Stats page is built from: the frame around a table, the fold that keeps
// a long one short, a routine's link, and the read of a section that has a source of its own.

import { api } from "/static/data/api.js";
import { fmtInt, fmtUsd, plural } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

/** An empty table cell that keeps its height. */
export const NBSP = "\u00a0";

/** The first `keep` rows, and ONE row that reveals the rest. The reveal row goes last: a hidden row
 *  takes no space, so the button sits under what is shown. */
export function foldRows(rows, keep, label) {
  if (rows.length <= keep) return rows;
  const rest = rows.slice(keep);
  const btn = el("button", { class: "btn small ghost" });
  const show = (open) => {
    for (const r of rest) r.hidden = !open;
    btn.textContent = open ? `show fewer ${label}` : `show all ${rows.length} ${label}`;
  };
  btn.onclick = () => show(rest[0].hidden);
  show(false);
  return [...rows, el("tr", { class: "fold-row" }, el("td", { colspan: "99" }, btn))];
}

/** A titled section around one horizontally scrollable table. `sub` says where the numbers come
 *  from: a string, an array of strings and nodes, or null when the title says everything. */
export function statSection(title, sub, head, body) {
  return el("div", { class: "stat-section" },
    el("h2", {}, title),
    sub ? el("div", { class: "sub" }, sub) : null,
    el("div", { class: "tablewrap boxed" },
      el("table", { class: "stat-table" },
        el("thead", {}, head), el("tbody", {}, ...body))));
}

/** The same section with no rows. It still renders: an absent section and one with nothing to report
 *  cannot be told apart. `state` is the empty state under the sub-line, if any. */
export function emptySection(title, sub, state = null) {
  return el("div", { class: "stat-section" },
    el("h2", {}, title), el("div", { class: "sub" }, sub), state);
}

/** What `path` serves, or null when it cannot be read: a section with its own source drops out
 *  alone and never takes the page with it. */
export async function readOrNull(path) {
  try { return await api(path); } catch { return null; }
}

/** The page of a routine or conversation; null when `kind` is neither, which is an archived one or
 *  one the instance does not hold. */
export function routineHref(slug, kind) {
  if (kind === "routine") return `#/routine/${slug}`;
  return kind === "conversation" ? `#/conversations/${slug}` : null;
}

/** `text` linked to `href`, or plain without one. */
export function linked(text, href) {
  return href ? el("a", { href }, text) : text;
}

/** What a slice's or a month's runs cost at list price. The server sums an unpriced run as 0 and
 *  counts it: with no such run a zero is a free route and reads $0.00; with nothing but zeros beside
 *  one the figure is not known and reads "—"; a sum that leaves runs out says how many. */
export function fmtNotional({ notional, unpriced_runs: unpriced }) {
  if (!unpriced) return fmtUsd(notional);
  return notional ? `${fmtUsd(notional)} + ${fmtInt(unpriced)} unpriced` : "—";
}

/** The tooltip that goes with it, "" when every run has a price. */
export function unpricedNote({ unpriced_runs: unpriced }) {
  return unpriced ? `${plural(unpriced, "run")} used tokens at no recorded price and `
    + `${unpriced === 1 ? "adds" : "add"} nothing to this figure` : "";
}
