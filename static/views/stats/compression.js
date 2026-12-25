// What the lossless OUTPUT COMPRESSOR bought each routine: engine behaviour, not a setting. A
// rejected result has no upside at all — the engine's own verification refused it after the
// compressor's time was paid — so a routine with more of those than applied previews is marked.
// Savings are the recorded estimate, never a billing reading.

import { th } from "/static/components/ui/table.js";
import { fmtDur, fmtInt, fmtNum, fmtPct } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";
import { emptySection, linked, routineHref, statSection } from "/static/views/stats/parts.js";

const TITLE = "Output compression by routine";

/** The compression table for `/api/stats`' `compression`; `kinds` maps a slug to its kind. */
export function compressionSection(c, kinds) {
  const rows = c?.rows || [];
  if (!rows.length) {
    return emptySection(TITLE, "no counted run yet — the tally is written to the durable "
      + "usage stream when a run finishes, so the first finished run fills this in.");
  }
  const t = c.totals;
  const num = (n) => el("td", { class: "num" }, n ? fmtInt(n) : "—");
  const head = el("tr", {}, th("routine"), th("runs", "", "num"),
    th("candidates", "successful command outputs; most are too small or are neither JSON nor logs", "num"),
    th("attempts", "candidates the compressor actually ran on", "num"),
    th("applied", "previews that replaced the observation the model read", "num"),
    th("~tokens saved", "estimated tokens saved by applied previews (preview chars ÷ 4) — an estimate, not billing", "num"),
    th("rejected", "the compressor's result failed the engine's own verification (JSON that did not survive it, or an unusable result): the original was kept and the time is gone", "num"),
    th("no gain", "compressed fine, but no smaller complete preview than the existing capped one", "num"),
    th("time", "wall clock spent inside the compressor, whatever the outcome", "num"));
  const body = rows.map((r) => el("tr", {},
    el("td", {}, linked(r.routine, routineHref(r.routine, kinds[r.routine]))),
    el("td", { class: "num" }, fmtInt(r.runs)),
    num(r.candidates),
    num(r.attempts),
    el("td", { class: "num" }, r.attempts
      ? `${fmtInt(r.applied)} (${fmtPct(r.applied / r.attempts)})` : "—"),
    num(r.tokens_saved),
    el("td", { class: r.fallback > r.applied ? "num warn" : "num" }, r.fallback ? fmtInt(r.fallback) : "—"),
    num(r.unchanged),
    el("td", { class: "num" }, r.seconds ? fmtDur(Math.round(r.seconds)) : "—")));
  const landed = t.attempts ? ` · ${fmtPct(t.applied / t.attempts)} of attempts landed` : "";
  return statSection(TITLE,
    [`${fmtInt(t.applied)} previews applied of ${fmtInt(t.attempts)} attempts${landed}, `,
     `~${fmtNum(t.tokens_saved)} tokens saved for ${fmtDur(Math.round(t.seconds))} of compressor time, `,
     `over ${fmtInt(c.records)} counted runs since ${String(c.since || "").slice(0, 10)}. `,
     "From the durable usage stream; savings are the recorded estimate, not a billing reading."],
    head, body);
}
