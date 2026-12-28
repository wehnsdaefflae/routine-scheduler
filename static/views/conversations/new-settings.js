// The settings of a conversation that does not exist yet, in the titled sections the routine page uses,
// behind one fold that is closed unless this browser left it open: a conversation starts on the
// instance's defaults. The first reply fires on create, so whatever has to govern it — rules, folders,
// permissions, the tool-call model — can only be chosen here.

import { abilitiesPanel } from "/static/components/abilities/panel.js";
import { rulePicker } from "/static/components/abilities/rule-picker.js";
import { connectionsCard } from "/static/components/settings/connections.js";
import { deliberationControl } from "/static/components/settings/deliberation.js";
import { rootsEditor } from "/static/components/settings/fs-roots.js";
import { isolationControl, SHARED_MACHINE } from "/static/components/settings/isolation.js";
import { settingsSection } from "/static/components/settings/section.js";
import { effortOptions, effortSelect, modelOption } from "/static/components/ui/model-picker.js";
import { api } from "/static/data/api.js";
import { forgetField } from "/static/lib/formpersist.js";
import { el, skeleton, storage } from "/static/lib/util.js";

const OPEN_KEY = "conv-new-setup-open";

//: The budget fields. A blank one keeps the instance's default, which its placeholder shows; -1 is no
//: ceiling, except for the ask timeout, which is always a number of minutes.
const BUDGETS = [
  { name: "max_turns", label: "turns / reply", title: "max turns per reply (-1 = unlimited)" },
  { name: "max_wall_clock_min", label: "minutes / reply", title: "max minutes per reply (-1 = unlimited)" },
  { name: "max_total_tokens", label: "tokens / reply", title: "max tokens per reply (-1 = unlimited)",
    width: 100 },
  { name: "max_cost", label: "$ / reply", title: "max $ per reply, notional spend (-1 = unlimited)" },
  { name: "ask_timeout_min", label: "ask timeout (min)", min: 1, placeholder: "default",
    title: "minutes a BLOCKING question waits before the reply continues on its stated default" },
  { name: "max_total_turns", label: "whole conversation (turns)",
    title: "max turns for the whole conversation (blank or -1 = unlimited)" },
];

const labelled = (label, gap, ...nodes) =>
  el("label", { class: "faint small row", style: `gap:${gap}px;align-items:center` }, label, ...nodes);

const union = (a, b) => [...new Set([...(a || []), ...(b || [])])];

const appendJson = (form, name, value) => form.append(name, JSON.stringify(value));

/** The model and effort of each role, as `{ node, append(form) }`. */
function modelFields() {
  const modelSelect = (unset, title) => el("select", { "data-nopersist": "", title },
    el("option", { value: "" }, unset));
  const main = modelSelect("default · system model", "main model");
  const tool = modelSelect("↳ same as main", "tool-call model");
  const uncensored = modelSelect("none · uncensored off",
    "uncensored model — where refused requests are delivered");
  const efforts = Object.fromEntries(["main", "tool_call", "uncensored"].map((role) =>
    [role, effortSelect([], "", { blank: "effort: default", "data-nopersist": "",
      "data-effort-role": role, title: `${role} reasoning effort` })]));

  api("/api/settings/models").then((r) => {
    if (r.system_model) main.options[0].textContent = `default · ${r.system_model}`;
    // an unset role takes the system's default, so turning it off needs a word of its own
    if (r.system_uncensored_model) {
      uncensored.options[0].textContent = `default · ${r.system_uncensored_model}`;
      uncensored.append(el("option", { value: "off" }, "off · uncensored off"));
    }
    for (const sel of Object.values(efforts)) sel.append(...effortOptions(r.effort_levels));
    for (const sel of [main, tool, uncensored]) {
      sel.append(...(r.models || []).map((m) => modelOption(m.name, m.window)));
    }
  }).catch(() => { /* the default options still work */ });

  return {
    node: el("div", { class: "col", style: "gap:8px" },
      labelled("main", 6, main, efforts.main),
      labelled("tool-call", 6, tool, efforts.tool_call),
      labelled("uncensored", 6, uncensored, efforts.uncensored)),
    append(form) {
      // `model` alone seeds main AND tool_call; a role of its own needs the whole map
      if (tool.value || uncensored.value) {
        const roles = {};
        if (main.value) roles.main = main.value;
        if (tool.value || main.value) roles.tool_call = tool.value || main.value;
        if (uncensored.value) roles.uncensored = uncensored.value;
        appendJson(form, "models", roles);
      } else if (main.value) form.append("model", main.value);
      const levels = Object.fromEntries(Object.entries(efforts)
        .filter(([, sel]) => sel.value).map(([role, sel]) => [role, sel.value]));
      if (Object.keys(levels).length) appendJson(form, "efforts", levels);
    },
  };
}

/** The budget inputs, as `{ node, showDefaults(budgets), append(form) }`. */
function budgetFields() {
  const inputs = BUDGETS.map(({ name, title, min = -1, placeholder = "∞", width = 80 }) =>
    [name, el("input", { type: "number", min: String(min), step: "1", placeholder, title,
      style: `width:${width}px` })]);
  return {
    node: el("div", { class: "row", style: "gap:12px;align-items:center;flex-wrap:wrap" },
      inputs.map(([, input], i) => labelled(BUDGETS[i].label, 4, input))),
    showDefaults(budgets) {
      for (const [name, input] of inputs) {
        const value = budgets[name];
        if (value != null) input.placeholder = value < 0 ? "∞" : String(value);
      }
    },
    append(form) {
      for (const [name, input] of inputs) {
        if (input.value.trim()) form.append(name, input.value.trim());
      }
    },
  };
}

/** The settings of a new conversation. Returns `node`, the fold; `append(form, confirmed)`, which adds
 *  every chosen value to the create form, merged with what the person confirmed of a playbook's setup
 *  (playbook-setup.js `value()`); and `forgetDrafts()`, for once the form was accepted. */
export function newConversationSettings() {
  const models = modelFields();
  const budgets = budgetFields();
  const workdir = el("input", { type: "text", placeholder: "~/path/to/project (optional)",
    style: "width:100%;max-width:420px" });
  const readRoots = rootsEditor([], { pickTitle: "read-only folder" });
  const writeRoots = rootsEditor([], { pickTitle: "read + write folder" });
  const deliberation = deliberationControl("standard");
  const permissionsHost = el("div", {});
  const rulesHost = el("div", {}, skeleton(["60%"]));
  let permissions = null;      // the panel and the picker, once the defaults arrived
  let rules = null;
  let connections = {};
  let place = "landlock";      // chosen on the page and always sent, so what it shows is what runs

  api("/api/conversations/defaults").then((d) => {
    if (d.deliberation) deliberation.set(d.deliberation);
    budgets.showDefaults(d.budgets || {});
    permissions = abilitiesPanel(d.permissions, d.capabilities);
    permissionsHost.replaceChildren(permissions.node);
    rules = rulePicker(d.library_rules || [], d.rules || []);   // no onSave: the form submits it
    rulesHost.replaceChildren(rules.node);
  }).catch(() => {
    permissionsHost.replaceChildren(el("div", { class: "muted small" },
      "permission defaults unavailable — the conversation starts with the standard set; ",
      "tune it in the header panel after it is created"));
  });

  const node = el("details", { class: "panel conv-setup", open: storage.get(OPEN_KEY) === "1" },
    el("summary", {},
      el("strong", {}, "Before you start"), " ",
      el("span", { class: "muted small" },
        "model, project directory, folder access, budgets, deliberation, rules, connections, "
        + "permissions — left closed, this conversation starts on the instance defaults; the "
        + "model and the permissions stay changeable from its header afterwards")),
    ...settingsSection("Model",
      "Which model answers this conversation and how hard it reasons — pick a model from the "
      + "catalog or start on the system default; effort is its own setting, so any model takes "
      + "any level. You can switch the main and uncensored models any time from the top "
      + "of the conversation; the tool-call model can only be set here, before the "
      + "conversation starts. The uncensored role is where the refusal-handling machinery "
      + "hands a refused request's essence, so leave it off unless you want that.",
      models.node),
    ...settingsSection("Project directory",
      "A folder on the server the agent may read and edit for this conversation. Leave empty "
      + "to keep it sandboxed to the conversation's own directory.",
      workdir),
    ...settingsSection("Folder access",
      "Extra folders this conversation may use, granted BEFORE the first reply fires — so "
      + "reply #1 already has them instead of asking mid-run. Read + write folders are also "
      + "readable; paths need not exist yet.",
      el("div", {},
        el("div", { class: "faint small" }, "read + write"), writeRoots.node,
        el("div", { class: "faint small mt" }, "read-only"), readRoots.node)),
    ...settingsSection("Where its commands run", SHARED_MACHINE,
      isolationControl(place, { onChange: (chosen) => { place = chosen; } })),
    ...settingsSection("Budgets",
      "Optional ceilings. The per-reply limits bound one turn of the agent's work; the "
      + "whole-conversation cap bounds the entire thread. Blank keeps the default; -1 means unlimited.",
      budgets.node),
    ...settingsSection("Deliberation",
      "How much of the model's reasoning is written down as it works — more paper is easier to "
      + "follow but costs tokens.",
      deliberation.node),
    ...settingsSection("General rules",
      "The shared practices this conversation holds. They are woven into its recipe when it "
      + "is created, so pick them NOW — a rule bound afterwards does not govern the first "
      + "reply, which fires as soon as you send.",
      rulesHost),
    ...settingsSection("Connections",
      "Bind an OAuth account per provider so the first reply can already act as that "
      + "account, instead of hitting an unbound connection and having to ask. Connect the "
      + "accounts themselves in Settings → Connections.",
      connectionsCard({}, { onChange: (bound) => { connections = bound; } })),
    ...settingsSection("Permissions & capabilities",
      "What this conversation is allowed to do — enforced by the engine on every action. These "
      + "govern the first reply, which fires as soon as you start, so set them here; you can "
      + "adjust them afterward from the conversation header.",
      permissionsHost));
  node.ontoggle = () => storage.set(OPEN_KEY, node.open ? "1" : "0");

  return {
    node,
    append(form, confirmed) {
      models.append(form);
      const project = workdir.value.trim() || confirmed.workdir;
      if (project) form.append("workdir", project);
      const reads = union(readRoots.value(), confirmed.fs_read_roots);
      const writes = union(writeRoots.value(), confirmed.fs_write_roots);
      if (reads.length) appendJson(form, "fs_read_roots", reads);
      if (writes.length) appendJson(form, "fs_write_roots", writes);
      form.append("isolation", place);
      budgets.append(form);
      form.append("deliberation", deliberation.value);
      if (permissions) {
        // a confirmed doc only joins the held ones: the server raises what a held doc requires
        const layers = permissions.value();
        layers.active = union(layers.active, confirmed.permissions);
        appendJson(form, "permissions", layers);
      }
      if (rules) appendJson(form, "rules", union(rules.selected, confirmed.rules));
      if (Object.keys(connections).length) appendJson(form, "connections", connections);
    },
    forgetDrafts() { forgetField(workdir); },
  };
}
