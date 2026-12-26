// The BETWEEN-RUNS prompt-cache gap, per routine: the provider drops the cache between two fires,
// and the next fire's first turn re-writes the whole prefix at the cache-write rate instead of
// reading it back.
//
// The premium is an UPPER BOUND — a warm first turn still writes part of its prefix — and only what
// has a recorded price is in it. A fire that could not be read is undetermined and shown as such: a
// partial measurement must never read as a complete one.

import { th } from "/static/components/ui/table.js";
import { fmtInt, fmtNum, fmtPct, fmtUsd, plural } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";
import { emptySection, linked, routineHref, statSection } from "/static/views/stats/parts.js";

const TITLE = "Between-runs prompt-cache gap";

/** Cold fires, and not one of them with a recorded price: their premium is unknown, not $0. */
const allUnpriced = (r) => r.cold > 0 && !r.priced_cold;
/** A mean over the priced cold fires alone; there is none without one. */
const perColdFire = (r) => (r.priced_cold ? fmtUsd(r.per_cold_fire) : "—");

function rowFor(slug, r, kinds) {
  const num = (text, warn = false) => el("td", { class: warn ? "num warn" : "num" }, text);
  const count = (n) => (n ? fmtInt(n) : "—");
  // cold on EVERY fire: the cache never survives the interval, so the premium is paid each time
  const alwaysCold = r.cold === r.fires && r.fires > 1;
  return el("tr", {},
    el("td", {}, linked(slug, routineHref(slug, kinds[slug]))),
    num(fmtInt(r.fires)),
    num(`${fmtInt(r.cold)} (${fmtPct(r.fires ? r.cold / r.fires : 0)})`, alwaysCold),
    num(count(r.warm)),
    num(fmtNum(r.cold_tokens)),
    num(allUnpriced(r) ? "—" : fmtUsd(r.premium_usd)),
    el("td", { class: "num", title: r.priced_cold
      ? `over the ${plural(r.priced_cold, "cold fire")} with a recorded price` : "" }, perColdFire(r)),
    num(fmtPct(r.warm_read_share)),
    num(count(r.undetermined), r.undetermined > 0),
    num(count(r.unpriced), r.unpriced > 0));
}

/** The paragraph over the table: the whole gap, and everything the premium leaves out. */
function summary(t) {
  const billed = allUnpriced(t)
    ? "at a cost no recorded price can name. "
    : `for ${fmtUsd(t.premium_usd)} above what a cache read would have cost`
      + (t.priced_cold ? ` (${perColdFire(t)} per ${t.unpriced ? "priced " : ""}cold fire). ` : ". ")
      + (t.unpriced ? `${fmtInt(t.unpriced)} cold fire(s) have no recorded price and add nothing to that figure. ` : "");
  const bound = t.warm_read_share == null
    ? "No warm first turn has been seen to say how much of its traffic one still writes, so this "
    : `A warm first turn still writes ${fmtPct(1 - t.warm_read_share)} of its traffic, so this `;
  return [`${fmtInt(t.cold)} of ${fmtInt(t.fires)} retained fires started COLD, `,
    `re-writing ${fmtNum(t.cold_tokens)} prompt tokens `, billed, bound,
    "is an upper bound on the saving, not a banked one — and runs that fell to retention are not in it. ",
    `A further ${fmtNum(t.warm_write_tokens)} tokens were re-written by WARM first turns and `,
    "are left unpriced: a usage row cannot say how much of that was expired prefix and how much "
    + "genuinely new content.",
    t.undetermined
      ? ` ${fmtInt(t.undetermined)} fire(s) could not be read at all and are undetermined, not zero.`
      : null];
}

/** The gap table for `/api/stats`' `cache_gap`; `kinds` maps a slug to its kind. */
export function cacheGapSection(gap, kinds) {
  const rows = Object.entries(gap?.by_routine || {});
  if (!rows.length) {
    return emptySection(TITLE, "no retained transcript carries a metered first turn yet — "
      + "this fills in as runs land.");
  }
  const head = el("tr", {}, th("routine"),
    th("fires", "retained runs whose first turn was metered", "num"),
    th("cold", "fires whose first turn wrote the prompt cache and read none of it: the cache had expired since the previous fire", "num"),
    th("warm", "fires whose first turn READ the cache: the prefix survived the interval", "num"),
    th("re-written", "prompt tokens re-written by cold first turns", "num"),
    th("premium", "what those re-writes were billed ABOVE a cache read, at the model's recorded rates — an upper bound on what keeping the cache warm could save", "num"),
    th("per cold fire", "the premium divided by the cold fires that have a recorded price; — when none has", "num"),
    th("warm read share", "of a WARM first turn's cache traffic, how much was read rather than written — the observed counterfactual, well under 100%, which is why the premium is an upper bound", "num"),
    th("undetermined", "fires whose first metered turn could not be read at all (no transcript, an unreadable file): the gap is UNDETERMINED for them, never counted as warm and never as zero", "num"),
    th("unpriced", "cold fires whose model the recorded price table does not price: counted, never estimated", "num"));
  return statSection(TITLE, summary(gap.totals), head,
    rows.map(([slug, r]) => rowFor(slug, r, kinds)));
}
