// The series the WEEKS strips draw — which reading of a week (`signals`, measures/changes), how its
// number is written, and the scale it is drawn on (sparkline.js `sparkStrip` takes the specs).

/** Numbers the way a counter wrote them. A share keeps a decimal under 10%, where whole percents
 *  would hide a change. */
const fmt = {
  count: (v) => String(Math.round(v)),
  share: (v) => (v > 0 && v < 0.1 ? `${(v * 100).toFixed(1)}%` : `${Math.round(v * 100)}%`),
  ratio: (v) => `×${v >= 10 ? v.toFixed(0) : v.toFixed(2)}`,
  per: (v) => String(Math.round(v * 100) / 100),
};

/** A signal read against a median: 1 is usual, and a log scale makes half and double equally far. */
const ratioSeries = (key, label, title) => ({
  key, label, title: `${title} — ×1.00 is usual (log scale, ×0.25–×4)`,
  pick: (w) => w.signals?.[key], format: fmt.ratio, log: true, lo: 0.25, hi: 4, ref: 1 });

const perRunSeries = (key, title) => ({
  key, label: key, title, pick: (w) => w.signals?.[key], format: fmt.per, lo: 0, minSpan: 0.5 });

const MET_RATE = { key: "met_rate", label: "lines met", title: "share of owed Done-when lines met",
  pick: (w) => w.signals?.met_rate, format: fmt.share, hi: 1, minSpan: 0.2 };
const INTERVENTIONS = perRunSeries("interventions", "your interventions per run");
const VOLUME = "context volume per run (fresh, output and cache tokens) against";

/** The whole fleet's weeks. */
export const FLEET_SERIES = [
  { key: "runs", label: "runs", title: "runs per week", pick: (w) => w.runs, format: fmt.count,
    lo: 0, minSpan: 1 },
  { key: "failed", label: "failed", title: "share of runs failed or aborted",
    pick: (w) => w.signals?.failed, format: fmt.share, lo: 0, minSpan: 0.1 },
  MET_RATE,
  ratioSeries("volume", "volume ×", `${VOLUME} each routine's own median`),
  INTERVENTIONS,
  perRunSeries("challenged", "claims the verifier challenged per run"),
  { key: "recipe_judged", label: "recipes judged", lo: 0, hi: 1, minSpan: 0.2,
    title: "share of the week's settled recipe changes whose both sides reached the minimum runs — the rest can only read “too few runs”",
    pick: (w) => w.recipe?.share, format: fmt.share },
];

/** One routine's own weeks. */
export const ROUTINE_SERIES = [
  ratioSeries("volume", "volume ×", `${VOLUME} this routine's own median`),
  ratioSeries("turns", "turns ×", "turns per run against this routine's own median"),
  MET_RATE,
  INTERVENTIONS,
];
