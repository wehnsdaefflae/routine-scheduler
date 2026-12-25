// Wrong turns grouped by CAUSE (GET /api/health/wrong-turns): a reply that came back well-formed and
// wrong, and was asked for again. Its run went on, so it is not blocked work; each row is a mistake
// that recurs, and one fix in the engine, the schema or the prompt removes it.

import { th } from "/static/components/ui/table.js";
import { fmtInt, fmtStamp } from "/static/lib/format.js";
import { el, emptyState } from "/static/lib/util.js";
import { emptySection, foldRows, linked, readOrNull, routineHref, statSection }
  from "/static/views/stats/parts.js";

const TITLE = "Wrong turns";
const WINDOW_DAYS = 7;
const NAMED = 3;

/** `{name: count}` as "name ×n, …": the first few, the whole list in the cell's title. */
function tallyCell(counts, hrefOf = () => null) {
  const pairs = Object.entries(counts);
  const named = pairs.slice(0, NAMED).flatMap(([name, n], i) => [
    i ? ", " : null, linked(`${name}${n > 1 ? ` ×${n}` : ""}`, name ? hrefOf(name) : null)]);
  return el("td", { class: "small", title: pairs.map(([k, n]) => `${k} ×${n}`).join("\n") },
    ...named,
    pairs.length > NAMED ? el("span", { class: "faint" }, ` +${pairs.length - NAMED}`) : null);
}

/** The wrong-turns section, or null when it cannot be read. `kinds` maps a slug to its kind. */
export async function wrongTurnsSection(kinds) {
  const d = await readOrNull(`/api/health/wrong-turns?days=${WINDOW_DAYS}`);
  if (!d) return null;
  const rows = d.rows;
  const sub = `turns that came back well-formed and wrong in the last ${d.window_days} days, `
    + "grouped by cause. Not blocked work — each was re-driven and its run went on — but every "
    + "row is a mistake that recurs, and one fix in the engine, schema or prompt removes it.";
  if (!rows.length) {
    return emptySection(TITLE, sub,
      emptyState("✓", "no wrong turns", "every turn in the window was taken as asked"));
  }
  const hrefOf = (slug) => routineHref(slug, kinds[slug] ?? "routine");
  const head = el("tr", {}, th("turns", "", "num"), th("cause"), th("routines"), th("models"),
    th("newest"));
  const body = rows.map((r) => el("tr", {},
    el("td", { class: "num" }, fmtInt(r.count)),
    el("td", { class: "small", title: r.detail },
      el("div", {}, r.cause), el("div", { class: "faint small" }, r.reason)),
    tallyCell(r.routines, hrefOf),
    tallyCell(r.models),
    el("td", { class: "faint small" }, fmtStamp(r.last_ts))));
  const more = d.causes > rows.length ? ` (the ${fmtInt(rows.length)} most frequent shown)` : "";
  return statSection(TITLE,
    [sub, el("div", {}, `${fmtInt(d.total)} wrong turns from ${fmtInt(d.causes)} causes${more}`)],
    head, foldRows(body, 8, "causes"));
}
