// The LIMITS & REACH group: the per-run ceilings, and what a run can reach beyond its own directory.
// Behind "more": how many runs are kept, the accounts its util calls act as, the machines it may
// reach and the check on its root commands.
//
// Budgets are a runaway BACKSTOP, never a pace: the Goal group says when a job is done. Roots,
// connections and machines say what is IN reach; an ability says what may be done with it.

import { el, toast } from "/static/lib/util.js";
import { settingsSection } from "/static/components/settings/section.js";
import { fieldBlock } from "/static/components/settings/field.js";
import { settingsGroup } from "/static/components/settings/group.js";
import { describe } from "/static/components/settings/digest.js";
import { connectionsCard } from "/static/components/settings/connections.js";
import { rootsEditor } from "/static/components/settings/fs-roots.js";
import { machinesCard } from "/static/components/settings/machines.js";
import { rootCheckControl } from "/static/components/settings/root-check.js";
import { ladderSwitch } from "/static/components/settings/ladder.js";

const KEEP_RUNS_DEFAULT = 30;

// Every budget: its key, label and help. `unlimited` takes -1 for no limit; `derived` takes 0 for
// "the engine works it out", which is why 0 is refused elsewhere.
const BUDGETS = [
  { key: "max_turns", label: "turns per run",
    help: "each model action is one turn; the run is stopped at the cap" },
  { key: "max_total_turns", label: "turns across all resumes", unlimited: true, derived: true,
    help: "the RUN-SPANNING cap: cumulative turns over every resume window (and every reply of a conversation). max_turns bounds ONE window and a resume re-bases it, so this is what bounds a resume chain; 0 = derive it as 3x max_turns (the default), -1 = deliberately unlimited" },
  { key: "max_wall_clock_min", label: "minutes per run", unlimited: true,
    help: "wall-clock ceiling (time waiting on you is credited back); -1 = unlimited" },
  { key: "max_total_tokens", label: "tokens per run", unlimited: true,
    help: "cumulative input+output tokens; -1 = unlimited (the default — turns bound the run)" },
  { key: "max_cost", label: "cost cap per run ($)", unlimited: true,
    help: "whole-dollar ceiling on NOTIONAL spend — what this run's tokens cost at the model's price, billed or not (a subscription route bills nothing per token); -1 = unlimited (the default)" },
  { key: "max_child_runs", label: "child runs per run",
    help: "how many child runs a run may start in total, its children's own included" },
  { key: "max_child_depth", label: "child-run depth",
    help: "how deep children may nest (children get half the parent's remainder)" },
  { key: "ask_timeout_min", label: "blocking-question timeout (min)",
    help: "minutes a blocking decision waits for you before the run continues without it (the question stays open on the Decisions page)" },
];

/** Why `v` is no value for `budget`, "" when it is one. */
function budgetProblem({ label, unlimited, derived }, v) {
  if (v >= 1 || (unlimited && v === -1) || (derived && v === 0)) return "";
  return `${label}: needs a positive number${unlimited ? " (or -1 = unlimited)" : ""}`
    + `${derived ? " (or 0 = derive from max_turns)" : ""}`;
}

/** A whole-number input that reports only a value `problem(v)` finds nothing wrong with; anything
 *  else is said and snaps back. */
function numberInput(value, { min, onValue, problem, attrs = {} }) {
  let kept = value;
  const input = el("input", { type: "number", min: String(min), value: String(value ?? ""),
    style: "width:110px", "data-nopersist": true, ...attrs, onchange: () => {
      const v = parseInt(input.value, 10);
      const why = problem(v);
      if (why) {
        input.value = String(kept ?? "");
        toast(why, 4000, { error: true });
        return;
      }
      kept = v;
      onValue(v);
    } });
  return input;
}

function budgetsEditor(value, set) {
  const current = { ...(value || {}) };
  return el("div", { "data-budgets": "" }, ...BUDGETS.map((budget) =>
    el("div", { class: "row", style: "margin:5px 0" },
      numberInput(current[budget.key], { min: budget.unlimited ? -1 : 0,
        attrs: { "data-budget": budget.key }, problem: (v) => budgetProblem(budget, v),
        onValue: (v) => { current[budget.key] = v; set({ ...current }); } }),
      el("span", { style: "min-width:220px" }, budget.label),
      el("span", { class: "muted small" }, budget.help))));
}

function retentionEditor(value, set) {
  return el("div", { class: "row" },
    numberInput(value ?? KEEP_RUNS_DEFAULT, { min: 1, attrs: { "data-keep-runs": "" },
      problem: (v) => (v >= 1 ? "" : "keep at least 1 run"), onValue: set }),
    el("span", {}, "runs kept"));
}

export function limitsGroup(ctx) {
  const { d, form } = ctx;
  const roots = (key, pickTitle, label) => fieldBlock(form, key, (value, set) =>
    rootsEditor(value || [], { pickTitle, onChange: set,
      emptyText: "none — the run only sees its own directory" }).node, { labels: { [key]: label } });

  const budgets = fieldBlock(form, "budgets", budgetsEditor);
  const readRoots = roots("fs_read_roots", "add a read-only root", "read-only roots");
  const writeRoots = roots("fs_write_roots", "add a read-write root", "read-write roots");
  // how deep oversight of this routine may go; how OFTEN it steps in is tuning (Models group)
  const ladder = fieldBlock(form, "ladder", (value, set) =>
    ladderSwitch(value || d.ladder, { onCommit: set, depthCeiling: d.max_child_depth }).node);
  const retention = fieldBlock(form, "keep_runs", retentionEditor);
  const connections = fieldBlock(form, "connections", (value, set) =>
    connectionsCard(value || {}, { onChange: set }));
  const machines = fieldBlock(form, "machines", (value, set) =>
    machinesCard(d.machine_catalog || [], value || [], { onChange: set }));
  const rootCheck = fieldBlock(form, "root_check", (value, set) =>
    rootCheckControl(value, { onChange: set }));

  const moreKeys = ["keep_runs", "connections", "machines", "root_check"];
  return settingsGroup({
    form, title: "Limits & reach", hint: "per-run ceilings · filesystem reach",
    keys: ["budgets", "fs_read_roots", "fs_write_roots", "ladder", ...moreKeys], moreKeys,
    digest: () => ["keep_runs", "connections", "machines"]
      .map((key) => describe(key, form.get(key))).join(" · "),
    sections: [
      ...settingsSection({ title: "Budgets", id: "budgets" },
        ["hard per-run ceilings, checked at every turn — the run is told at 85% so it can wind down ",
         "deliberately. A runaway backstop, not a pace: the Goal group says when a job is done."],
        budgets.node),
      ...settingsSection({ title: "Filesystem roots", id: "fs-roots" },
        ["directories this routine may reach beyond its own — browse to each. A read-only root can ",
         "be read; a read-write root can be read AND written. Every util subprocess is jailed to ",
         "these roots intersected with what the util itself declares, so a path missing here is a ",
         "path the run cannot reach at all. ",
         el("strong", {}, "Read-write roots are powerful"), ": one that covers this routine's own ",
         "directory unlocks editing its OWN recipe (main.md / stages / tuning.yaml) — the same ",
         "lever the routine-improver holds. routine.yaml stays sealed regardless. Takes effect ",
         "at the next run."],
        el("div", { class: "field" }, el("span", {}, "read-only roots"), readRoots.node),
        el("div", { class: "field mt" }, el("span", {}, "read-write roots"), writeRoots.node)),
      ...settingsSection({ title: "Oversight", id: "ladder" },
        ["the ESCALATION LADDER: every `turn interval` turns, a supervisor run reads this run's ",
         "recent progress — what it said, what it repeated, what failed — and may hand down a ",
         "directive that redirects it. The supervisor cannot see the run's context and the run ",
         "cannot see the supervisor's; its budget is its own, so the worker loses no turns. ",
         el("strong", {}, "Off by default"), ": this is the switch that decides whether runs of ",
         "this routine are watched at all, which is why it is yours and not machine-tunable. ",
         "A rung that fires is visible on the run page — the transcript records it and the rail ",
         "carries an oversight strip. How OFTEN it fires is tuning: Models → Rung intervals."],
        ladder.node),
    ],
    more: [
      ...settingsSection({ title: "Retention", id: "retention" },
        ["how many finished run directories to keep — older ones are pruned (transcripts gzip ",
         "first). The durable usage stream (spend, health) survives pruning."],
        retention.node),
      ...settingsSection({ title: "Connections", id: "connections" }, null, connections.node),
      ...settingsSection({ title: "Machines", id: "machines" }, null, machines.node),
      ...settingsSection({ title: "Root command check", id: "root-check" }, null, rootCheck.node),
    ],
  });
}
