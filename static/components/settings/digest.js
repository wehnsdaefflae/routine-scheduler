// One short line per settings value, for a reader shown a value rather than its control: what a
// changed field was, what the pattern carries, what a closed "more" menu holds, what a library
// pattern sets. One vocabulary, so a value is spelled the same wherever it is summarised.

import { plural } from "/static/lib/format.js";
import { declinedIds } from "/static/components/settings/grants.js";
import { WEEKDAYS_SHORT } from "/static/components/settings/friendly-spec.js";
import { exposureRows } from "/static/components/settings/secret-exposure.js";

const BUDGET_WORDS = {
  max_turns: "turns", max_total_turns: "turns overall", max_wall_clock_min: "min",
  max_total_tokens: "tokens", max_cost: "$", max_child_runs: "children",
  max_child_depth: "depth", ask_timeout_min: "min per ask",
};

const JUDGE_WORDS = { run: "the run proves it", you: "you decide", date: "on its date" };

const list = (values, none = "none", max = 4) => {
  const items = (values || []).map(String);
  if (!items.length) return none;
  return items.length > max
    ? `${items.slice(0, max).join(", ")} +${items.length - max}` : items.join(", ");
};

const joined = (parts, none) => parts.filter(Boolean).join(" · ") || none;

/** `key: value` for every entry that holds one. */
const pairs = (map, none) =>
  joined(Object.entries(map || {}).map(([key, value]) => value && `${key}: ${value}`), none);

function scheduleLine(spec) {
  const f = spec?.friendly || spec || {};
  switch (f.frequency) {
    case "disabled": return "disabled — no new runs";
    case "manual": case undefined: return "manual — only when started";
    case "hourly": return `hourly at :${String(f.minute ?? 0).padStart(2, "0")}`;
    case "daily": return `daily at ${f.time}`;
    case "weekly":
      return `weekly on ${(f.weekdays || []).map((d) => WEEKDAYS_SHORT[d] || d).join(", ")
        || "no day"} at ${f.time}`;
    case "monthly": return `monthly on day ${f.day} at ${f.time}`;
    case "custom": return `custom cron ${f.cron}`;
    default: return String(f.frequency);
  }
}

function gateLine(gate) {
  const checks = (gate?.checks || []).map((c) => String(c.kind || "?").replaceAll("_", " "));
  if (!checks.length) return "off — every scheduled fire starts a run";
  return `${gate.enabled ? "on" : "off"} · ${plural(checks.length, "check")}: `
    + `${list(checks)}${gate.enabled ? ` · answers within ${gate.timeout_s}s` : ""}`
    + (gate.enabled && gate.run_written === false ? " · runs do not write the next fire's" : "");
}

function finishLine(doc) {
  const outcomes = (doc?.outcomes || []).length;
  return joined([outcomes && plural(outcomes, "outcome"),
                 doc?.until && `stops after ${doc.until}`], "none — runs until you switch it off");
}

function budgetLine(budgets) {
  return Object.entries(BUDGET_WORDS).filter(([key]) => budgets && key in budgets)
    .map(([key, words]) => {
      const amount = budgets[key] === -1 ? "∞" : budgets[key];
      return words === "$" ? `$${amount}` : `${amount} ${words}`;
    }).join(" · ");
}

/** The rule and own-config approvals are named only where they depart from `always`, which every
 *  routine starts from. */
function capabilitiesLine(caps) {
  const c = caps || {};
  const lowered = (label, level) => level && level !== "always" && `${label}: ${level}`;
  return joined([
    (c.actions || []).length && `actions ${list(c.actions)}`,
    (c.utils || []).length && `utils ${list(c.utils)}`,
    c.confirm && `util approval: ${c.confirm}`,
    lowered("rule approval", c.rule_confirm),
    c.runs && `previous runs: ${c.runs}`,
    c.reminders && `reminders: ${c.reminders}`,
    // only `global` writes a reminder anyone approves
    c.reminders === "global" && c.remind_confirm && `reminder approval: ${c.remind_confirm}`,
    lowered("own config", c.config_confirm),
    c.jobs === "on" && "keeps jobs",
  ], "none");
}

function grantsLine(grants) {
  const secrets = Object.entries(exposureRows(grants));
  const exposed = secrets.filter(([, granted]) => granted).map(([name]) => name);
  const withheld = secrets.filter(([, granted]) => !granted).map(([name]) => name);
  const declined = declinedIds(grants).length;
  return joined([exposed.length && `exposes ${list(exposed)}`,
                 withheld.length && `withholds ${list(withheld)}`,
                 declined && `${declined} declined`], "nothing decided — asks on first use");
}

const rootsLine = (roots) => list(roots, "none", 3);

const LINES = {
  schedule: scheduleLine,
  run_gate: gateLine,
  triggers: (rows) => joined((rows || []).map((t) => `${t.type} (cooldown ${t.cooldown_s ?? 0}s)`),
                             "no triggers"),
  improve: (on) => (on ? "included in improvement" : "left out of improvement"),
  // on by default, so a missing value reads as chaining
  chain_actions: (on) => (on === false ? "one action per reply" : "actions chain"),
  permissions: (slugs) => list(slugs, "no conduct permissions"),
  capabilities: capabilitiesLine,
  rules: (slugs) => ((slugs || []).length ? `${plural(slugs.length, "rule")}: ${list(slugs)}`
    : "no general rules"),
  reminders: (ids) => list(ids, "no shared reminders"),
  grants: grantsLine,
  finish_line: finishLine,
  budgets: budgetLine,
  keep_runs: (n) => `keeps ${n} runs`,
  fs_read_roots: rootsLine,
  fs_write_roots: rootsLine,
  connections: (bound) => Object.entries(bound || {}).map(([p, account]) => `${p}: ${account}`)
    .join(", ") || "no accounts bound",
  machines: (names) => list(names, "no machines"),
  root_check: (mode) =>
    `root check: ${{ any: "every tool call", off: "off" }[mode] || "remote commands"}`,
  models: (byRole) => pairs(byRole, "system default"),
  efforts: (byRole) => pairs(byRole, "provider default"),
  screen_claims: (on) => (on ? "claims may be screened" : "the prose judge checks every claim"),
  deliberation: (level) => String(level || "standard"),
  // a rung height nobody is watching under is noise, so the off state says only that
  ladder: (l) => (l?.enabled ? `supervised, at most ${l.rung_height ?? 3} rungs` : "not supervised"),
  ladder_turn_interval: (n) => `a rung every ${n ?? 50} turns`,
  // absent is not "unset": the engine derives it
  oversight_turns: (n) => (n ? `${n} turns per rung` : "rung budget derived from the interval"),
  tags: (tags) => list(tags, "no tags"),
};

/** The value of one field in a few words; a field with no words of its own shows the value. */
export function describe(key, value) {
  if (Object.hasOwn(LINES, key)) return LINES[key](value);
  return value === null || value === undefined || value === "" ? "—" : String(value);
}

/** Like `describe`, but a list (`shape` "set" in the payload's `meta`) and a finish line's outcomes
 *  are spelled out in full — for a reader with room for them. */
export function describeFull(key, value, shape) {
  if (shape === "set" && (value || []).length) return value.join(", ");
  if (key === "finish_line" && (value?.outcomes || []).length) {
    const outcomes = value.outcomes.map((o) =>
      `${o.text} (${JUDGE_WORDS[o.judge] || o.judge}${o.date ? ` ${o.date}` : ""})`);
    return `${outcomes.join("; ")}${value.until ? ` · stops after ${value.until}` : ""}`;
  }
  return describe(key, value);
}
