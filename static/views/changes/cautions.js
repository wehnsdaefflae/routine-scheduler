// The CAUTIONS of a routine: what the between-turn feed raised there — the reminders in force with
// this routine's own tally, and the rule assists that have fired. A hold costs the run a turn, so a
// caution that fires without ever changing a decision is one to delete, and the tally is where that
// is seen.

import { th } from "/static/components/ui/table.js";
import { el } from "/static/lib/util.js";

const tallyTable = (heads, rows) => el("div", { class: "tablewrap" },
  el("table", { class: "list stack" },
    el("thead", {}, el("tr", {}, ...heads.map((h) => th(h)))), el("tbody", {}, ...rows)));

/** One cell per outcome label, in the server's order; a label never given is a dash. */
const labelCells = (labels, stats) => labels.map((k) =>
  el("td", { class: "num" }, stats[k] ? String(stats[k]) : "—"));

function reminderRow(r, labels, onForget) {
  const stats = r.stats || {};
  return el("tr", { "data-rem": r.id },
    el("td", {}, el("span", { class: "ref-tag", title: r.id }, r.id),
      el("span", { class: `chip ${r.scope === "global" ? "" : "ok"}`, style: "margin-left:6px" }, r.scope)),
    el("td", { class: "mono small", title: r.regex }, r.regex),
    el("td", { class: "muted", title: r.description }, r.description),
    el("td", { class: "num" }, String(stats.fires || 0)),
    ...labelCells(labels, stats),
    el("td", {}, r.scope === "local"
      ? el("button", { class: "btn small danger", onclick: () => onForget(r.id, r.regex) }, "delete")
      // a curated reminder belongs to the library; the routine owns only its tally
      : el("span", { class: "muted small", title: "curated — remove it on the Library tab" }, "library")));
}

function assistRow(a, labels) {
  return el("tr", {},
    el("td", { title: a.key }, a.rule,
      a.retired ? el("span", { class: "muted small" }, " · no longer bound") : null),
    el("td", { class: "muted" }, a.moment || "—"),
    el("td", { class: "muted" }, a.payload || "—"),
    el("td", { class: "num" }, String(a.fires)),
    ...labelCells(labels, a.stats || {}));
}

/** The section's nodes for a health payload's `cautions`, none when nothing was raised. A reminder's
 *  row carries `data-rem`, the address its links land on; `onForget(id, regex)` deletes a local one. */
export function cautionSections({ reminders = [], assists = [], labels = [] }, onForget) {
  if (!reminders.length && !assists.length) return [];
  const out = [el("h3", { class: "mt" }, "cautions"),
    el("div", { class: "muted small" },
      "what the between-turn feed raised here — a hold costs the run a turn, so a pattern "
      + "that fires without ever changing a decision is one to delete")];
  if (reminders.length) {
    out.push(tallyTable(["reminder", "pattern", "consequence", "fires", ...labels, ""],
      reminders.map((r) => reminderRow(r, labels, onForget))));
  }
  if (assists.length) {
    out.push(el("div", { class: "muted small mt" }, "rule assists that have fired"),
      tallyTable(["rule", "moment", "payload", "fires", ...labels],
        assists.map((a) => assistRow(a, labels))));
  }
  return out;
}
