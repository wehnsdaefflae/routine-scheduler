// The Stats page's charts, which the reader shapes: each card is a metric × grouping × range × form
// over the per-run records, and the set of cards is kept in this browser.

import { GROUPS, METRICS, RANGES, chartNode, colorMap, hideTip } from "/static/components/ui/charts.js";
import { el, storage } from "/static/lib/util.js";

const CHARTS_KEY = "rsched.stats.charts";
const DEFAULT_CHARTS = [
  { metric: "volume", group: "none", range: 30, type: "bars" },
  { metric: "cost", group: "endpoint", range: 30, type: "bars" },
];

function loadSpecs() {
  try {
    const got = JSON.parse(storage.get(CHARTS_KEY) || "");
    if (Array.isArray(got) && got.length) return got;
  } catch { /* nothing stored, or not ours: the defaults */ }
  return DEFAULT_CHARTS.map((c) => ({ ...c }));
}

function select(options, value, onChange, labelOf = (v) => v) {
  const node = el("select", { class: "chart-sel", "data-nopersist": "" },
    ...options.map((o) => el("option", { value: o, selected: String(o) === String(value) }, labelOf(o))));
  node.onchange = () => onChange(node.value);
  return node;
}

/** One card: the spec's four pickers, its remove button and the plot. `onChange` runs after a pick,
 *  `onRemove` when the card goes. */
function chartCard(spec, runs, { colorOf, onChange, onRemove }) {
  const plot = el("div", { class: "chart-plot" });
  const draw = () => {
    hideTip();
    plot.replaceChildren(chartNode(spec, runs, colorOf(spec.group)));
  };
  const pick = (field, read = (v) => v) => (v) => { spec[field] = read(v); draw(); onChange(); };
  const remove = el("button", { class: "btn small", title: "remove this chart" }, "×");
  const card = el("div", { class: "panel chart-card" },
    el("div", { class: "row chart-config" },
      select(Object.keys(METRICS), spec.metric, pick("metric"), (m) => METRICS[m].label),
      select(Object.keys(GROUPS), spec.group, pick("group"), (g) => GROUPS[g]),
      select(RANGES, spec.range, pick("range", Number), (r) => `${r} days`),
      select(["bars", "line"], spec.type, pick("type")),
      el("span", { style: "margin-left:auto" }, remove)),
    plot);
  remove.onclick = () => { card.remove(); onRemove(); };
  draw();
  return card;
}

/** The charts section over `runs`, one record per kept run. A group's colours are ranked over the
 *  whole dataset, so a range or filter never repaints an entity. */
export function chartsSection(runs) {
  const specs = loadSpecs();
  const colours = {};
  const colorOf = (group) => (colours[group] ??= colorMap(runs, group));
  const save = () => storage.set(CHARTS_KEY, JSON.stringify(specs));
  const cardFor = (spec) => chartCard(spec, runs, { colorOf, onChange: save,
    onRemove: () => { specs.splice(specs.indexOf(spec), 1); save(); } });

  const cards = el("div", {}, ...specs.map(cardFor));
  const add = el("button", { class: "btn small" }, "+ add chart");
  add.onclick = () => {
    const spec = { metric: "runs", group: "routine", range: 30, type: "bars" };
    specs.push(spec);
    save();
    cards.append(cardFor(spec));
  };
  return el("div", { class: "stat-section" },
    el("h2", {}, "charts"),
    el("div", { class: "muted small", style: "margin-bottom:8px" },
      "each card is yours to shape: metric × grouping × range × form, over every kept run. ",
      "Layouts persist in this browser."),
    cards, el("div", { class: "row mt" }, add));
}
