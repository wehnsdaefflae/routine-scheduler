// The MODELS group: which catalog model runs each role and how hard it reasons, which decision
// model answers its decide calls, and whether that one may screen a finish's claims. Behind "more":
// how much of the thinking lands on paper, and how often oversight steps in.

import { el } from "/static/lib/util.js";
import { effortSelect, uncatalogedOption } from "/static/components/ui/model-picker.js";
import { settingsSection } from "/static/components/settings/section.js";
import { fieldBlock } from "/static/components/settings/field.js";
import { settingsGroup } from "/static/components/settings/group.js";
import { describe } from "/static/components/settings/digest.js";
import { deliberationControl } from "/static/components/settings/deliberation.js";
import { ladderIntervals } from "/static/components/settings/ladder.js";
import { claimScreen } from "/static/views/routine/settings/claim-screen.js";

const CHAT_ROLES = [["main", "the orchestrator loop (children inherit it by default)"],
                    ["tool_call", "the llm util"],
                    ["uncensored", "a refused turn or llm call is referred here"],
                    ["supervisor", "an escalation-ladder rung's overseer"]];
// These two name a DECISION model (Settings → Decision endpoints), never a chat one.
const DECISION_ROLES = [["decision", "the decide util"],
                        ["decision_media", "decide calls that carry images"]];
const TURN_INTERVAL_DEFAULT = 50;

/** What an unset chat role resolves to, as the ENGINE resolves it (config/base.py): the roles do not
 *  share one default. `d` is the routine detail, `main` the draft's main model. */
function unsetModelLabel(role, d, main) {
  const system = d.system_model;
  if (role === "uncensored") {
    return d.system_uncensored_model ? `— uncensored default (${d.system_uncensored_model}) —`
      : "— off · a refusal is not referred —";
  }
  if (role === "supervisor") return main || system ? `— main (${main || system}) —` : "— main —";
  if (role === "tool_call" && d.system_tool_call_model) {
    return `— tool-call default (${d.system_tool_call_model}) —`;
  }
  return system ? `— system default (${system}) —` : "— system default —";
}

/** What an unset effort runs at: the level belonging to the instance default that answers for the
 *  role, or the provider's own once the routine names a model. */
function unsetEffortLabel(role, d, model) {
  const level = role === "tool_call" && d.system_tool_call_model
    ? d.system_tool_call_effort : d.system_effort;
  return !model && level ? `effort: system (${level})` : "effort: provider default";
}

/** What an unset decision role resolves to; an image call tries the decision role first. */
function unsetDecisionLabel(role, defaults = {}) {
  const inst = defaults[role] || (role === "decision_media" ? defaults.decision : null);
  if (role === "decision") return inst ? `— instance default (${inst}) —` : "— instance default —";
  return "— the decision role if it takes images, else "
    + `${inst ? `the instance default (${inst})` : "the instance default"} —`;
}

/** A role's model <select>. `options` are [value, label]; a stored name they lack stays offered,
 *  marked with `missing`, so it can be seen and changed. */
function modelSelect(role, blank, options, current, missing, onPick) {
  const sel = el("select", { "data-model-role": role, "data-nopersist": true,
    onchange: () => onPick(sel.value) },
    blank,
    ...options.map(([value, label]) => el("option", { value }, label)),
    uncatalogedOption(current, options.map(([value]) => value), missing));
  sel.value = current || "";
  return sel;
}

function roleRow(role, meaning, ...controls) {
  return el("div", { class: "row", style: "margin:5px 0" },
    el("span", { class: "ref-tag", style: "min-width:92px;text-align:center" }, role),
    el("span", { class: "muted small", style: "min-width:150px" }, meaning), ...controls);
}

/** Every role's model and effort: one decision over both keys, `value` and `set` holding
 *  `{ models, efforts }`. */
function rolesEditor(d, value, set) {
  const models = { ...(value.models || {}) };
  const efforts = { ...(value.efforts || {}) };
  const put = (map, role, choice) => {
    if (choice) map[role] = choice; else delete map[role];
    set({ models: { ...models }, efforts: { ...efforts } });
  };
  const unset = (label) => el("option", { value: "" }, label);
  const catalog = (d.catalog || []).map((name) => [name, name]);
  const decisions = d.decision_catalog || [];
  // the supervisor falls back to main, so its unset label follows main while that is edited
  const supervisorUnset = unset(unsetModelLabel("supervisor", d, models.main));

  const chatRow = ([role, meaning]) => {
    const blank = role === "supervisor" ? supervisorUnset : unset(unsetModelLabel(role, d));
    // `off` is a choice only while the instance names a model that would otherwise be used
    const offered = role === "uncensored" && (d.system_uncensored_model || models[role] === "off")
      ? [["off", "off · a refusal is not referred"], ...catalog] : catalog;
    const model = modelSelect(role, blank, offered, models[role], "not in the catalog", (choice) => {
      put(models, role, choice);
      if (role === "main") supervisorUnset.textContent = unsetModelLabel("supervisor", d, choice);
    });
    const effort = effortSelect(d.effort_levels, efforts[role], {
      blank: unsetEffortLabel(role, d, models[role]),
      "data-effort-role": role, "data-nopersist": true, "aria-label": `${role} reasoning effort`,
      title: "how hard the model reasons on each turn",
      onchange: () => put(efforts, role, effort.value) });
    return roleRow(role, meaning, model, effort);
  };
  const decisionRow = ([role, meaning]) => {
    const offered = decisions.filter((m) => role !== "decision_media" || m.images)
      .map((m) => [m.name, m.images ? `${m.name} · text + images` : m.name]);
    return roleRow(role, meaning, modelSelect(role, unset(unsetDecisionLabel(role, d.decision_defaults)),
      offered, models[role], "not a decision model here", (choice) => put(models, role, choice)));
  };
  return el("div", {}, ...CHAT_ROLES.map(chatRow),
    ...(decisions.length ? DECISION_ROLES.map(decisionRow) : []), referrals(d));
}

/** How often the uncensored model answered in place of the role's own; null for never. */
function referrals(d) {
  if (!d.referrals_total) return null;
  const month = d.spend?.current?.referrals || 0;
  return el("div", { class: "muted small mt",
    title: "turns or llm calls the main/tool model refused and the uncensored model answered instead (from the durable usage stream)" },
    `↪ uncensored referrals: ${d.referrals_total} total` + (month ? ` · ${month} this month` : ""));
}

export function modelsGroup(ctx) {
  const { d, form } = ctx;
  const models = fieldBlock(form, ["models", "efforts"], (value, set) => rolesEditor(d, value, set));
  const deliberation = fieldBlock(form, "deliberation", (value, set) =>
    deliberationControl(value || "standard", { onCommit: set }).node);
  // tuning, beside the other tuning key; whether runs are overseen at all is in Limits & reach
  const intervals = fieldBlock(form, ["ladder_turn_interval", "oversight_turns"], (value, set) =>
    ladderIntervals({ interval: value.ladder_turn_interval, turns: value.oversight_turns },
                    { onCommit: set }).node,
    { labels: { ladder_turn_interval: "turn interval", oversight_turns: "rung budget" } });

  const moreKeys = ["deliberation", "ladder_turn_interval", "oversight_turns"];
  return settingsGroup({
    form, title: "Models", hint: "which model runs each role, and how hard it reasons",
    keys: ["models", "efforts", "screen_claims", ...moreKeys], moreKeys,
    digest: () => `deliberation ${describe("deliberation", form.get("deliberation"))}`
      + ` · rung every ${form.get("ladder_turn_interval") ?? TURN_INTERVAL_DEFAULT} turns`,
    sections: [...settingsSection({ title: "Models", id: "models" },
      d.catalog?.length
        ? "which catalog model this routine uses for each role, and how hard it reasons (effort applies to whichever model serves the role — a failover included) — leave on system default to fall back to the system model"
          + (d.decision_catalog?.length ? "; the decision roles pick from the decision models and fall back to the instance's decision defaults" : "")
        : "add a model in Settings first",
      models.node),
    ...settingsSection({ title: "Claim screen", id: "claim-screen" },
      "every finish has its met claims checked by the prose judge. With this on, the decision model "
      + "answers instead when it is sure of every claim, but only while the two have agreed on all "
      + "of this routine's newest compared claims; one disagreement brings the judge back. Takes "
      + "effect at the next run.",
      claimScreen(ctx))],
    more: [
      ...settingsSection({ title: "Deliberation", id: "deliberation" },
        "how much of the model's thinking lands on paper — the say and notes every action "
        + "carries. A live run is re-levelled from its own page.",
        deliberation.node),
      ...settingsSection({ title: "Rung intervals", id: "ladder-intervals" },
        ["how often the escalation ladder fires and what a rung costs. These are TUNING, so a "
         + "meta-routine may re-level them on measured evidence; whether this routine is "
         + "supervised at all is yours, in ",
         el("strong", {}, "Limits & reach → Oversight"),
         ". They change nothing while the ladder is off."],
        intervals.node),
    ],
  });
}
