// The model line of a conversation's header: the model and reasoning effort of its roles, switched at
// any point. A save patches the config every later reply boots on; a live reply is switched as well,
// at its next turn boundary.

import { effortSelect, modelOption, uncatalogedOption } from "/static/components/ui/model-picker.js";
import { api } from "/static/data/api.js";
import { act, el } from "/static/lib/util.js";

const SELECT = { class: "tight", style: "width:auto;padding:3px 6px" };

/** The `models` map to save, with `picked` the names on screen. The server replaces the whole map, so a
 *  role left out is a role DELETED: what this line does not offer is carried through.
 *
 *  The tool-call role is only chosen when a conversation is created, and seeded from main otherwise. A
 *  stored one that differs from main was chosen and stays; one that equals it goes on following main. */
function modelsToSave(stored, picked) {
  const models = {};
  const chosenTool = stored.tool_call && stored.tool_call !== stored.main ? stored.tool_call : "";
  const roles = { ...picked, tool_call: chosenTool || picked.main,
                  decision_media: stored.decision_media };
  for (const [role, name] of Object.entries(roles)) if (name) models[role] = name;
  return models;
}

/** The line for the conversation in `detail`. */
export function modelLine(detail, { slug, isLive }) {
  const stored = detail.models || {};
  const meta = detail.catalog_meta || {};
  const catalog = detail.catalog || [];
  const systemMain = detail.system_model || "system model";
  const systemUncensored = detail.system_uncensored_model;

  const modelSelect = (role, unset, title) => el("select", { ...SELECT, title },
    el("option", { value: "" }, unset),
    catalog.map((n) => modelOption(n, meta[n], { selected: stored[role] === n })),
    uncatalogedOption(stored[role], role === "uncensored" ? [...catalog, "off"] : catalog));
  const effortPicker = (role, title) => effortSelect(detail.effort_levels, detail.efforts?.[role] || "",
    { ...SELECT, blank: "effort: default", title });

  const main = modelSelect("main", `default · ${systemMain}`, "main model");
  const uncensored = modelSelect("uncensored",
    systemUncensored ? `default · ${systemUncensored}` : "none · uncensored off",
    "uncensored model — where refused requests are delivered");
  // an unset role takes the system's default, so turning it off needs a word of its own
  if (systemUncensored || stored.uncensored === "off") {
    uncensored.append(el("option", { value: "off", selected: stored.uncensored === "off" },
      "off · uncensored off"));
  }
  const supervisor = modelSelect("supervisor", "default · this thread's main model",
    "supervisor model — an escalation-ladder rung's overseer");
  const mainEffort = effortPicker("main", "main reasoning effort");
  const uncensoredEffort = effortPicker("uncensored", "uncensored reasoning effort");
  // offered once the instance has decision models; the image role is a routine-page setting
  const decisions = detail.decision_catalog || [];
  const decision = !decisions.length ? null : el("select", { ...SELECT, "data-model-role": "decision",
    title: "decision model — what this conversation's decide calls ask" },
    el("option", { value: "" }, `default · ${detail.decision_defaults?.decision || "instance"}`),
    decisions.map((m) => el("option", { value: m.name, selected: stored.decision === m.name }, m.name)),
    uncatalogedOption(stored.decision, decisions.map((m) => m.name), "not a decision model here"));

  /** What is on screen. Read once per save: a pick changed while the save is out is not part of it. */
  const picked = () => ({
    models: { main: main.value, uncensored: uncensored.value, supervisor: supervisor.value,
              decision: decision ? decision.value : stored.decision },
    efforts: { main: mainEffort.value, uncensored: uncensoredEffort.value } });

  // The models as last saved. The server refuses a map that names a model its catalog lost, so such a
  // map is sent only when a pick changed it: a new effort must not fail for a model nobody touched.
  let savedNames = JSON.stringify(picked().models);
  const known = new Set([...catalog, "off", ...decisions.map((m) => m.name)]);

  async function save({ models: names, efforts: levels }) {
    const models = modelsToSave(stored, names);
    // replaced whole as well; the tool-call effort is set at creation and carried through
    const efforts = Object.fromEntries(Object.entries(
      { ...levels, tool_call: detail.efforts?.tool_call }).filter(([, level]) => level));
    const sendModels = JSON.stringify(names) !== savedNames
      || Object.values(models).every((name) => known.has(name));
    const saved = await api(`/api/conversations/${slug}`,
      { method: "PATCH", body: { ...(sendModels ? { models } : {}), efforts } });
    savedNames = JSON.stringify(names);
    if (isLive() && detail.run_id) {
      for (const kind of ["main", "uncensored"]) {
        // a name the catalog lost cannot be switched to, and would take the effort down with it
        const model = catalog.includes(names[kind]) ? names[kind] : "", effort = levels[kind];
        if (!model && !effort) continue;
        // the reply may have ended meanwhile; the config is saved either way
        await api(`/api/runs/${detail.run_id}/model`,
          { method: "POST", body: { model, effort, kind } }).catch(() => {});
      }
    }
    return saved;
  }
  const savedMessage = ({ models, efforts }) => `model → ${models.main || systemMain}`
    + (efforts.main ? ` · ${efforts.main}` : "")
    + (models.uncensored ? ` · uncensored → ${models.uncensored}` : "");

  const apply = el("button", { class: "btn small primary", hidden: true }, "apply");
  apply.onclick = async () => {
    const choice = picked();
    if (await act(apply, () => save(choice), savedMessage(choice))) apply.hidden = true;
  };
  for (const sel of [main, mainEffort, uncensored, uncensoredEffort, supervisor, decision]) {
    if (sel) sel.onchange = () => { apply.hidden = false; };
  }
  const label = (text) => el("span", { class: "faint small" }, text);
  return el("span", { class: "conv-model" },
    label("model"), main, mainEffort,
    label("uncensored"), uncensored, uncensoredEffort,
    label("supervisor"), supervisor,
    ...(decision ? [label("decide"), decision] : []), apply);
}
