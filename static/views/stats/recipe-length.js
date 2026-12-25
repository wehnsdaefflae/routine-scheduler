// How much INSTRUCTION each routine carries, beside what it costs. The bar is not in a usage
// series' colour: it is prose mass, not spend.

import { th } from "/static/components/ui/table.js";
import { fmtInt } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";
import { NBSP, routineHref, statSection } from "/static/views/stats/parts.js";

const STEADY = 0.05;   // a recipe within 5% of its baseline has not moved

function trendChip(d, days) {
  const base = d.chars_baseline;
  if (!base) return NBSP;                       // no git history that far back
  const [cls, word] = d.chars > base * (1 + STEADY) ? ["partial", "↑ growing"]
    : d.chars < base * (1 - STEADY) ? ["ok", "↓ shrinking"] : ["bare", "→ steady"];
  return el("span", { class: `chip ${cls}`, title: `${fmtInt(base)} chars ${days}d ago` }, word);
}

/** One bar per routine, longest first, with its trend against its own git history; null without
 *  a routine. */
export function recipeSection(recipes) {
  const rows = Object.entries(recipes?.by_routine || {}).sort(([, a], [, b]) => b.chars - a.chars);
  if (!rows.length) return null;
  const longest = Math.max(rows[0][1].chars, 1);
  const days = recipes.trend_days;
  const body = rows.map(([slug, d]) => el("tr", {},
    el("td", {}, el("a", { href: routineHref(slug, "routine") }, slug)),
    el("td", { class: "recipe-bar-cell" },
      el("div", { class: "recipe-bar", style: `width:${Math.max(1, Math.round((d.chars / longest) * 100))}%` })),
    el("td", { class: "num" }, fmtInt(d.chars)),
    el("td", {}, trendChip(d, days))));
  return statSection("Recipe length by routine",
    `instruction mass (main.md + stages/ + tuning.yaml, chars) with its trend vs the recipe ${days} days ago — from each routine's git history`,
    el("tr", {}, th("routine"), el("th", { style: "width:40%" }, "length"), th("chars", "", "num"),
      th("trend")),
    body);
}
