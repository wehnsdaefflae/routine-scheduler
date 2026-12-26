// The roll-up of every kept run (GET /api/stats): the headline tiles, one table per dimension it is
// sliced by, and how the runs ended.
//
// A run costs its VOLUME, the whole context the model processed; `tokens` leaves the cache out. The
// prompt cache is read by its SHARE, never by its reads alone: those stay high on a transport that
// re-writes the conversation every turn.

import { th } from "/static/components/ui/table.js";
import { fmtDur, fmtInt, fmtNum, fmtPct, fmtUsd, plural } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";
import { NBSP, fmtNotional, linked, routineHref, statSection, unpricedNote }
  from "/static/views/stats/parts.js";

const LOW_CACHE_SHARE = 0.5;

const cacheTraffic = (d) => d.tokens_cached + d.tokens_cache_write;
const volumeOf = (d) => d.tokens_in + d.tokens_out + cacheTraffic(d);

/** Cache reads ÷ all cache traffic; null when the endpoint reports none, which is absence and not a
 *  bad share. */
function cacheShare(d) {
  return cacheTraffic(d) ? d.tokens_cached / cacheTraffic(d) : null;
}

function tile(label, value, sub) {
  return el("div", { class: "stat" },
    el("div", { class: "v" }, value), el("div", { class: "l" }, label), el("div", { class: "s" }, sub));
}

/** The headline tiles over the `totals` of every kept run. */
export function headlineTiles(t) {
  return el("div", { class: "stats" },
    tile("total runs", fmtInt(t.runs), `${fmtInt(t.routines)} routines · ${fmtInt(t.conversations)} conversations`),
    tile("volume", fmtNum(volumeOf(t)), `${fmtNum(t.tokens_in)} in · ${fmtNum(t.tokens_out)} out · cache ${fmtNum(cacheTraffic(t))}`),
    tile("prompt cache", fmtPct(cacheShare(t)),
      `${fmtNum(t.tokens_cached)} read · ${fmtNum(t.tokens_cache_write)} written`),
    tile("notional cost", t.unpriced_runs && !t.notional ? "—" : fmtUsd(t.notional),
      t.unpriced_runs ? `at list price · ${plural(t.unpriced_runs, "run")} unpriced` : "at list price"),
    tile("cost", fmtUsd(t.cost), "provider-reported"),
    tile("compute time", fmtDur(t.elapsed_s), "summed wall-clock"),
    tile("success rate", fmtPct(t.success_rate), "finished ÷ graded"));
}

function cacheCell(d) {
  const share = cacheShare(d);
  if (share == null) return el("td", { class: "num muted" }, NBSP);
  return el("td", { class: share < LOW_CACHE_SHARE ? "num cache-low" : "num",
                    title: `${fmtNum(d.tokens_cached)} read · ${fmtNum(d.tokens_cache_write)} written` },
    fmtPct(share));
}

/** One slice as a table, null when it is empty. `extra` names the string columns beside the key,
 *  each `[label, field]`, and `hrefOf(key, row)` its link. */
function sliceTable(title, slice, keyLabel, { extra = [], hrefOf = () => null } = {}) {
  const rows = Object.entries(slice || {});
  if (!rows.length) return null;
  const num = (text) => el("td", { class: "num" }, text);
  const head = el("tr", {}, th(keyLabel), ...extra.map(([label]) => th(label)),
    th("runs", "", "num"), th("tokens in", "", "num"), th("tokens out", "", "num"),
    th("volume", "the whole context the model processed: fresh + output + cache reads + cache writes", "num"),
    th("cache", "prompt-cache read share: reads ÷ (reads + writes). Blank = this endpoint reports no cache traffic", "num"),
    th("notional", "what these tokens cost at list price, whatever transport carried them: $0.00 on a free route, — when no price is recorded", "num"),
    th("cost", "", "num"), th("time", "", "num"));
  const body = rows.map(([key, d]) => el("tr", {},
    el("td", {}, linked(key, hrefOf(key, d))),
    ...extra.map(([, field]) => el("td", {}, d[field] || NBSP)),
    num(fmtInt(d.runs)), num(fmtInt(d.tokens_in)), num(fmtInt(d.tokens_out)),
    num(fmtNum(volumeOf(d))), cacheCell(d),
    el("td", { class: "num", title: unpricedNote(d) }, fmtNotional(d)),
    num(fmtUsd(d.cost)), num(fmtDur(d.elapsed_s))));
  return statSection(title, null, head, body);
}

/** The slice tables, in the server's order (volume, descending); an empty slice is null. */
export function sliceTables(agg) {
  return [
    // `model` beside `tool_call`: the same value in both means this routine's cheap turns run its
    // expensive model, so a role swap saves nothing
    sliceTable("By routine / conversation", agg.by_routine, "name", {
      extra: [["kind", "kind"], ["endpoint", "endpoint"], ["model", "model"],
              ["tool_call", "tool_call_model"]],
      hrefOf: (slug, d) => routineHref(slug, d.kind) }),
    sliceTable("By model", agg.by_model, "model"),
    sliceTable("By endpoint", agg.by_endpoint, "endpoint"),
    sliceTable("By kind", agg.by_kind, "kind"),
  ];
}

/** How many runs stand in each state, null when none is known. */
export function outcomesSection(byState) {
  const states = Object.entries(byState || {});
  if (!states.length) return null;
  return el("div", { class: "stat-section" },
    el("h2", {}, "run outcomes"),
    el("div", { class: "chip-row" },
      ...states.map(([s, n]) => el("span", { class: `chip chip-${s}` }, `${s}: ${fmtInt(n)}`))));
}
