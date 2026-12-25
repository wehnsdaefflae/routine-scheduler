// How a measured change reads: its VERDICT as a chip, its three DIMENSIONS as tiny marks, WHAT
// changed as a compact line, and each signal's two sides with a ▲▼ mark. Colour is state, on the
// chip vocabulary; summons, which means a person should look, is a choice of the page that shows a
// verdict, never a verdict's own colour. Every mark carries a glyph and its word in a tooltip, so
// nothing is told by colour alone. The names are the server's (measures/changes/).

import { fmtNum, fmtPct } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

/** verdict → [chip class, glyph, what it means]. */
const VERDICTS = {
  improved: ["ok", "▲", "some dimension got better and none got worse"],
  regressed: ["failed", "▼", "some dimension got worse and none got better"],
  mixed: ["partial", "◆", "better in one way, worse in another — a person weighs it"],
  "no effect": ["idle", "=", "nothing moved past its noise threshold"],
  measuring: ["v-measuring", "…", "the newest change — its after-window is still filling"],
  "too few runs": ["disabled", "∅", "another change came before either side had enough runs"],
};

/** A verdict as a chip; `text` replaces the word (a routine's slug in the fleet roll-up). */
export function verdictChip(verdict, { text = "", href = "", summons = false } = {}) {
  const [cls, glyph, why] = VERDICTS[verdict] || ["idle", "?", ""];
  const attrs = { class: `chip bare ${summons ? "v-summons" : cls}`, "data-verdict": verdict,
                  title: text ? `${text} — ${verdict}: ${why}` : `${verdict}: ${why}` };
  const body = [el("span", { class: "v-glyph", "aria-hidden": "true" }, glyph), text || verdict];
  return href ? el("a", { ...attrs, href }, ...body) : el("span", attrs, ...body);
}

/** The dimensions a change is judged in, in the order they are always shown. */
export const DIMENSIONS = ["correctness", "completeness", "effectiveness"];
const DIM_MARK = { better: "+", worse: "−", mixed: "±", same: "·" };

/** The three dimensions as three tiny marks. */
export function dimMarks(dimensions = {}) {
  return el("span", { class: "dim-marks" }, ...DIMENSIONS.map((d) => {
    const state = dimensions[d] || "same";
    return el("span", { class: `dim-mark ${state}`, "data-dim": d, "data-state": state,
                        title: `${d}: ${state}` }, DIM_MARK[state] || "·");
  }));
}

const short = (v) => (v ? String(v).slice(0, 7) : "—");
const HASHED = new Set(["recipe", "config"]);

/** One `what` entry as compact mono text: "recipe 1a2b3c4→3c4d5e6", "model Opus high→Sonnet
 *  high", "rule web-research" with + for added and − for removed. */
export function whatText(w) {
  if (w.kind === "rule") {
    const sign = !w.from ? "+" : !w.to ? "−" : "";
    return `${sign}rule ${w.name}`;
  }
  const [a, b] = HASHED.has(w.kind) ? [short(w.from), short(w.to)] : [w.from || "—", w.to || "—"];
  return `${w.kind} ${a}→${b}`;
}

/** Every `what` entry of a change on one line, each with its whole values in the tooltip. */
export function whatChanged(what = []) {
  return el("span", { class: "chg-what" }, ...what.map((w, i) => [
    i ? el("span", { class: "faint" }, " · ") : null,
    el("span", { title: `${w.kind}${w.name ? ` ${w.name}` : ""}: ${w.from || "—"} → ${w.to || "—"}` },
      whatText(w))]));
}

const SHARES = new Set(["failed", "partial", "met_rate", "cache_share", "util_failures"]);

/** A signal's value as its kind reads: a share as a percentage, elapsed seconds as minutes, a
 *  per-run mean as a short decimal. */
export function fmtSignal(name, v) {
  if (v === null || v === undefined) return "—";
  if (SHARES.has(name)) return fmtPct(v);
  if (name === "volume") return fmtNum(v);
  if (name === "elapsed_s") return (v / 60).toFixed(1);
  return String(Math.round(v * 100) / 100);
}

/** ▲ the number went up, ▼ down — coloured only by whether that was better or worse. */
export function signalMark(sig) {
  const { before: b, after: a, verdict } = sig;
  const glyph = b == null || a == null || a === b ? "·" : a > b ? "▲" : "▼";
  const tone = verdict > 0 ? "better" : verdict < 0 ? "worse" : "same";
  return el("span", { class: `sig-mark ${tone}`, "data-tone": tone,
                      title: verdict > 0 ? "better" : verdict < 0 ? "worse" : "within its noise" },
    glyph);
}
