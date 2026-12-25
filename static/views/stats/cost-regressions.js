// Which routines' costs REGRESSED lately, and whose regression it is (GET
// /api/health/cost-regressions): the routine's own, the host's — such a row names no routine — or
// unknown. Not blocked work: a regression is how the fleet is changing. A row leads to the
// routine's development view, whose Per-run cost panel shows what was compared.

import { th } from "/static/components/ui/table.js";
import { fmtNum, fmtPct, fmtStamp } from "/static/lib/format.js";
import { el, emptyState } from "/static/lib/util.js";
import { emptySection, foldRows, linked, readOrNull, statSection } from "/static/views/stats/parts.js";

const TITLE = "Cost regressions";
const WINDOW_DAYS = 30;

/** scope → [chip class, word, what it means]. Only the routine's own regression is a warning: the
 *  other two withhold that claim. */
const SCOPE = {
  routine: ["chip partial", "this routine's", "the routine regressed against its own earlier runs "
    + "while most comparable routines did not"],
  host: ["chip bare", "the host's", "most comparable routines degraded in the same window — a "
    + "condition of the box, not of one routine"],
  unattributable: ["chip bare", "cause unknown", "too few routines had comparable runs in this "
    + "window to tell the routine from the host"],
};

const num = (v) => (v == null ? "—" : fmtNum(v));
const movedCell = (before, after, fmt) =>
  el("td", { class: "num" }, `${fmt(before)} → ${fmt(after)}`);

function whoseCell(r) {
  const href = r.slug ? `#/changes/${r.slug}` : null;
  if (r.subject) return el("td", {}, linked(r.subject, href));
  return el("td", {}, el("div", {}, "the host"), href
    ? el("div", { class: "faint small" }, "detected on ", linked(r.slug, href)) : null);
}

function attributionCell(r) {
  const [cls, word, why] = SCOPE[r.scope] || ["chip bare", r.scope || "—", ""];
  const peers = r.peers_compared == null ? "" : ` · ${r.peers_degraded ?? 0} of `
    + `${r.peers_compared} comparable routines degraded`;
  return el("td", { class: "small", title: r.detail },
    el("span", { class: cls, title: why }, word),
    el("span", { class: "faint" }, peers),
    el("div", { class: "faint small" }, r.detail));
}

/** The cost-regressions section, or null when it cannot be read. */
export async function costRegressionsSection() {
  const d = await readOrNull(`/api/health/cost-regressions?days=${WINDOW_DAYS}`);
  if (!d) return null;
  const sub = `the newest cost-trend finding per routine in the last ${d.window_days} days: its `
    + "last runs measured clearly worse than the ones before them, and the fleet read over the "
    + "same window to say whose regression it is. Follow a routine to its development view for "
    + "the per-run cost profile behind the finding.";
  if (!d.rows.length) {
    return emptySection(TITLE, sub, emptyState("✓", "no cost regressions",
      `no routine's runs got clearly worse in the last ${d.window_days} days`));
  }
  const head = el("tr", {}, th("whose"), th("attribution"), th("turns", "", "num"),
    th("volume", "", "num"), th("fail rate", "", "num"), th("newest"));
  const body = d.rows.map((r) => el("tr", {},
    whoseCell(r),
    attributionCell(r),
    movedCell(r.turns_median_before, r.turns_median_after, num),
    movedCell(r.volume_median_before, r.volume_median_after, num),
    movedCell(r.fail_rate_before, r.fail_rate_after, fmtPct),
    el("td", { class: "faint small" }, fmtStamp(r.ts))));
  return statSection(TITLE, sub, head, foldRows(body, 8, "routines"));
}
