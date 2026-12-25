// The new-conversation composer (the #/conversations no-slug mount): first message,
// playbook picker, and the pre-start settings — model, budgets, deliberation, project
// directory and permissions — split from conversations/page.js. prefillComposer() carries the last
// user text of a forked ([new-topic]) conversation over.
//
// D57: the pre-start settings are laid out with the SAME titled-section vocabulary the
// routine config page uses (components/settings/section.js), so a setting reads and looks
// the same on both surfaces. Only the fields a conversation actually submits are shown here;
// a conversation has no schedule, triggers or retention, so those routine sections are absent.

import { api, apiUpload } from "/static/data/api.js";
import { deliberationControl } from "/static/components/settings/deliberation.js";
import { adminToggle } from "/static/views/conversations/admin-toggle.js";
import { filePicker } from "/static/components/files/file-picker.js";
import { rootsEditor } from "/static/components/settings/fs-roots.js";
import { connectionsCard } from "/static/components/settings/connections.js";
import { abilitiesPanel } from "/static/components/abilities/panel.js";
import { playbookPicker } from "/static/views/conversations/playbook-picker.js";
import { playbookSetup } from "/static/views/conversations/playbook-setup.js";
import { rulePicker } from "/static/components/abilities/rule-picker.js";
import { settingsSection } from "/static/components/settings/section.js";
import { forgetField } from "/static/lib/formpersist.js";
import { navigate } from "/static/lib/router.js";
import { modelOption } from "/static/components/ui/model-picker.js";
import { el, skeleton, storage, toast, toastError } from "/static/lib/util.js";

// The fork hand-off is MODULE state, not storage: it crosses one in-page navigation and no
// reload, and a storage read throws in a browser that blocks site data.
let prefill = "";
export function prefillComposer(text) { prefill = text || ""; }

//: whether the composer's pre-start settings block was left open, per browser
const SETUP_OPEN_KEY = "conv-new-setup-open";

export function mountComposerOnly(main) {
  const text = el("textarea", { rows: 5,
    placeholder: "What should the agent do? The first message becomes the conversation's task…" });
  if (prefill) { text.value = prefill; prefill = ""; }
  // Playbook picker (the use-instruction analog): a picked playbook's brief seeds the
  // conversation; the first-message box then just SPECIALIZES it, and may be left empty.
  //
  // D307: a LIST OF CARDS above the message box, not a `<select>` under it — each playbook's
  // `when`, axis and tags are readable before anything is clicked, so somebody who does not
  // know playbooks exist can still see what they are for. The selection is the same value the
  // `<select>` held and is posted as the same `playbook` field; the empty-library case mounts
  // nothing at all (views/conversations/playbook-picker.js).
  // D313: a picked playbook's `setup:` is PRE-FILLED AND SHOWN here, and applies only when the
  // person confirms it (views/conversations/playbook-setup.js holds that rule: its `value()` is empty
  // until then, so selecting a playbook cannot change a setting). The confirmed values are
  // merged into the ORDINARY form fields below — the same validators, the same permission
  // cascade, no second door.
  const pbSetup = playbookSetup();
  let catalog = [];
  const pbSel = playbookPicker(() => {
    text.placeholder = pbSel.value
      ? "Optional — anything specific for this run? The playbook is the brief…"
      : "What should the agent do? The first message becomes the conversation's task…";
    pbSetup.render(catalog.find((p) => p.slug === pbSel.value)?.setup);
  });
  api("/api/playbooks").then((r) => {
    catalog = r.playbooks || [];
    pbSel.render(catalog);
  }).catch(() => { /* library unreachable — no list, plain conversation still works */ });
  const workdir = el("input", { type: "text", placeholder: "~/path/to/project (optional)",
    style: "width:100%;max-width:420px" });
  // Pre-start budgets: per-REPLY ceilings + a cumulative cap over the WHOLE conversation
  // (all optional — blank keeps the default; -1 = unlimited).
  const turnsIn = el("input", { type: "number", min: "-1", step: "1", placeholder: "∞",
    style: "width:80px", title: "max turns per reply (-1 = unlimited)" });
  const totalTurnsIn = el("input", { type: "number", min: "-1", step: "1", placeholder: "∞",
    style: "width:80px", title: "max turns for the whole conversation (blank or -1 = unlimited)" });
  const minsIn = el("input", { type: "number", min: "-1", step: "1", placeholder: "∞",
    style: "width:80px", title: "max minutes per reply (-1 = unlimited)" });
  const tokIn = el("input", { type: "number", min: "-1", step: "1", placeholder: "∞",
    style: "width:100px", title: "max tokens per reply (-1 = unlimited)" });
  // D216 (c): the SPEND backstop and the question timeout. A conversation starts with every
  // ceiling at -1, so it was the one run type with a human driving it AND no dollar cap, while a
  // routine could set one; and `ask_timeout_min` decides how long a BLOCKING question waits
  // before the reply continues on its stated default — directly meaningful where questions are
  // the medium.
  const costIn = el("input", { type: "number", min: "-1", step: "1", placeholder: "∞",
    style: "width:80px", title: "max $ per reply, notional spend (-1 = unlimited)" });
  const askIn = el("input", { type: "number", min: "1", step: "1", placeholder: "default",
    style: "width:80px", title: "minutes a BLOCKING question waits before the reply continues on its stated default" });
  // Pre-start model picker: pick a catalog model by NAME (or fall back to the system model),
  // so a conversation can start on the right model instead of system-default-then-switch.
  // Options carry the model's context window and disable ones the harness cannot run
  // (R112/R128 — the create endpoint refuses those too; the picker says so up front).
  const roleSel = (fallbackLabel, title) => el("select", { "data-nopersist": "", title },
    el("option", { value: "" }, fallbackLabel));
  const modelSel = roleSel("default · system model", "main model");
  const toolSel = roleSel("↳ same as main", "tool-call model");
  const uncSel = roleSel("none · uncensored off", "uncensored model — where refused requests are delivered");
  // Each role's reasoning effort — a setting of its own, never a catalog row per level.
  const effortSel = (role) => el("select", { "data-nopersist": "", "data-effort-role": role,
    title: `${role} reasoning effort` }, el("option", { value: "" }, "effort: default"));
  const efforts = { main: effortSel("main"), tool_call: effortSel("tool_call"),
                    uncensored: effortSel("uncensored") };
  api("/api/settings/models").then((r) => {
    if (r.system_model) modelSel.options[0].textContent = `default · ${r.system_model}`;
    // an unset uncensored role takes the fleet default; `off` is how to refer nothing instead
    if (r.system_uncensored_model) {
      uncSel.options[0].textContent = `default · ${r.system_uncensored_model}`;
      uncSel.append(el("option", { value: "off" }, "off · uncensored off"));
    }
    for (const sel of Object.values(efforts))
      (r.effort_levels || []).forEach((l) => sel.append(el("option", { value: l }, l)));
    (r.models || []).forEach((m) => {
      modelSel.append(modelOption(m.name, m.window));
      toolSel.append(modelOption(m.name, m.window));
      uncSel.append(modelOption(m.name, m.window));
    });
  }).catch(() => { /* settings unreachable — the default option still works */ });
  // D70: folder access granted at CREATE time — the roots land on the conversation's
  // config before the engine boots, so reply #1 already has them (the workdir above
  // stays the project directory; these are extra grants, e.g. a data folder).
  const readRoots = rootsEditor([], { pickTitle: "read-only folder" });
  const writeRoots = rootsEditor([], { pickTitle: "read + write folder" });
  // Permissions + deliberation govern reply #1, which fires on create — so they must be set
  // here (afterwards the conversation header panel takes over). Fed by /api/conversations/defaults.
  const delib = deliberationControl("standard");
  const permsHost = el("div", {});   // the permissions panel appends here once defaults load
  let permPanel = null;
  // F339: rules and connections are PRE-START choices too. A rule especially — reply #1 fires
  // the moment you send; its digest names only the rules routine.yaml held at that boot.
  const rulesHost = el("div", {}, skeleton(["60%"]));
  let rulePick = null;
  let pickedConnections = {};
  api("/api/conversations/defaults").then((d) => {
    if (d.deliberation) delib.set(d.deliberation);
    const b = d.budgets || {};
    // -1 is "no ceiling" — the default for every reply budget (conversations.py)
    const shown = (v) => (v < 0 ? "∞" : String(v));
    if (b.max_turns != null) turnsIn.placeholder = shown(b.max_turns);
    if (b.max_wall_clock_min != null) minsIn.placeholder = shown(b.max_wall_clock_min);
    if (b.max_total_tokens != null) tokIn.placeholder = shown(b.max_total_tokens);
    if (b.max_cost != null) costIn.placeholder = shown(b.max_cost);
    // ask_timeout_min is a positive number of minutes, never -1: an unlimited wait is what the
    // stated default exists to end, so it is shown as itself rather than through `shown`.
    if (b.ask_timeout_min != null) askIn.placeholder = String(b.ask_timeout_min);
    permPanel = abilitiesPanel(d.permissions, d.capabilities);
    permsHost.replaceChildren(permPanel.node);
    // no onSave → the picker renders no apply button; its `selected` rides the form
    rulePick = rulePicker(d.library_rules || [], d.rules || []);
    rulesHost.replaceChildren(rulePick.node);
  }).catch(() => {
    permsHost.replaceChildren(el("div", { class: "muted small" },
      "permission defaults unavailable — the conversation starts with the standard set; ",
      "tune it in the header panel after it is created"));
  });
  const { picker, files, clearFiles, wirePaste } = filePicker();
  wirePaste(text);
  // D66: the Admin toggle on the CREATE composer — reply #1 fires on create, so admin must be
  // armable HERE; the per-conversation toggle only governs the messages after that. The server
  // re-validates the token and drops the one-shot marker on the first run.
  const admin = adminToggle({
    title: "start this conversation with the full toolset — sends the admin token on create",
    prompt: "Admin token — lifts capability gating for this conversation, starting with the first "
      + "reply. Stored for this browser session only; the server re-checks it on every request.",
    onMsg: "admin on — this conversation starts with the full toolset",
    offMsg: "admin off — the conversation starts normally",
  });
  const send = el("button", { class: "btn primary" }, "start conversation");
  send.onclick = async () => {
    if (!text.value.trim() && !pbSel.value) { toast("write the first message or pick a playbook"); return; }
    // D313: an unanswered setup proposal HOLDS the start — never dropped without a word.
    if (pbSetup.pending) { pbSetup.demand(); return; }
    send.disabled = true;
    try {
      const fd = new FormData();
      fd.append("text", text.value);
      if (pbSel.value) fd.append("playbook", pbSel.value);
      // Model roles: if only main is picked, send the `model` shorthand (seeds main +
      // tool_call). If tool_call or the uncensored role is set too, send the
      // full per-role `models` map so a conversation can START with an uncensored model configured.
      if (toolSel.value || uncSel.value) {
        const roles = {};
        if (modelSel.value) { roles.main = modelSel.value; roles.tool_call = modelSel.value; }
        if (toolSel.value) roles.tool_call = toolSel.value;
        if (uncSel.value) roles.uncensored = uncSel.value;
        fd.append("models", JSON.stringify(roles));
      } else if (modelSel.value) {
        fd.append("model", modelSel.value);
      }
      const levels = Object.fromEntries(Object.entries(efforts)
        .filter(([, sel]) => sel.value).map(([role, sel]) => [role, sel.value]));
      if (Object.keys(levels).length) fd.append("efforts", JSON.stringify(levels));
      // D313: what the person CONFIRMED on the playbook's setup panel, merged into the fields
      // the composer already posts — never a field of its own. `pbSetup.value()` is empty
      // unless the confirmation was clicked, so an unconfirmed (or unticked, or deselected)
      // proposal adds nothing here; and because the values ride the ordinary fields they pass
      // the ordinary validators server-side, grant enforcer and permission cascade included.
      const confirmedSetup = pbSetup.value();
      const union = (a, b) => [...new Set([...(a || []), ...(b || [])])];
      const wd = workdir.value.trim() || confirmedSetup.workdir || "";
      if (wd) fd.append("workdir", wd);
      const reads = union(readRoots.value(), confirmedSetup.fs_read_roots);
      const writes = union(writeRoots.value(), confirmedSetup.fs_write_roots);
      if (reads.length) fd.append("fs_read_roots", JSON.stringify(reads));
      if (writes.length) fd.append("fs_write_roots", JSON.stringify(writes));
      if (turnsIn.value.trim()) fd.append("max_turns", turnsIn.value.trim());
      if (totalTurnsIn.value.trim()) fd.append("max_total_turns", totalTurnsIn.value.trim());
      if (minsIn.value.trim()) fd.append("max_wall_clock_min", minsIn.value.trim());
      if (tokIn.value.trim()) fd.append("max_total_tokens", tokIn.value.trim());
      if (costIn.value.trim()) fd.append("max_cost", costIn.value.trim());
      if (askIn.value.trim()) fd.append("ask_timeout_min", askIn.value.trim());
      fd.append("deliberation", delib.value);
      if (permPanel) {
        // The confirmed permission docs join the panel's `active` list and nothing else: the
        // SERVER raises the capabilities each held doc requires and floors them back to those
        // docs (resolve_permission_layers). So confirming `shell` grants exactly what holding
        // the shell permission grants — the validator is untouched and remains the only door.
        const layers = permPanel.value();
        layers.active = union(layers.active, confirmedSetup.permissions);
        fd.append("permissions", JSON.stringify(layers));
      }
      if (rulePick) fd.append("rules",
        JSON.stringify(union(rulePick.selected, confirmedSetup.rules)));
      if (Object.keys(pickedConnections).length)
        fd.append("connections", JSON.stringify(pickedConnections));
      for (const f of files()) fd.append("files", f);
      const r = await apiUpload("/api/conversations", fd, admin.headers());
      forgetField(text); forgetField(workdir);   // submitted — never refill the next composer
      clearFiles();
      navigate(`#/conversations/${r.slug}`);
    } catch (err) { toastError(err, 5000); send.disabled = false; }
  };

  const budgetRow = el("div", { class: "row", style: "gap:12px;align-items:center;flex-wrap:wrap" },
    el("label", { class: "faint small row", style: "gap:4px;align-items:center" },
      "turns / reply", turnsIn),
    el("label", { class: "faint small row", style: "gap:4px;align-items:center" },
      "minutes / reply", minsIn),
    el("label", { class: "faint small row", style: "gap:4px;align-items:center" },
      "tokens / reply", tokIn),
    el("label", { class: "faint small row", style: "gap:4px;align-items:center" },
      "$ / reply", costIn),
    el("label", { class: "faint small row", style: "gap:4px;align-items:center" },
      "ask timeout (min)", askIn),
    el("label", { class: "faint small row", style: "gap:4px;align-items:center" },
      "whole conversation (turns)", totalTurnsIn));

  // THE PRE-START SETTINGS ARE A DETOUR, not the page. Eight sections rendered flat under the
  // task box made the landing screen 12 600px: MODEL, PROJECT DIRECTORY, FOLDER ACCESS,
  // BUDGETS, DELIBERATION, GENERAL RULES (5 bound cards + 25 available), CONNECTIONS,
  // PERMISSIONS (5 + 20) — thirty screens of configuration under a page whose one action is
  // at the top. All of it is still here, unchanged, behind one disclosure that says what
  // starting without opening it means. It starts CLOSED at every width — the operator starts
  // conversations on the defaults — and the choice is remembered per browser, so somebody who
  // always tunes the model opens it once.
  const setup = el("details", { class: "panel conv-setup",
    open: storage.get(SETUP_OPEN_KEY) === "1" },
    el("summary", {},
      el("strong", {}, "Before you start"), " ",
      el("span", { class: "muted small" },
        "model, project directory, folder access, budgets, deliberation, rules, connections, "
        + "permissions — left closed, this conversation starts on the instance defaults; the "
        + "model and the permissions stay changeable from its header afterwards")),
    // the pre-start settings — the same titled-section vocabulary the routine page uses
    ...settingsSection("Model",
      "Which model answers this conversation and how hard it reasons — pick a model from the "
      + "catalog or start on the system default; effort is its own setting, so any model takes "
      + "any level. You can switch the main and uncensored models any time from the top "
      + "of the conversation; the tool-call model can only be set here, before the "
      + "conversation starts. The uncensored role is where the refusal-handling machinery "
      + "hands a refused request's essence, so leave it off unless you want that.",
      el("div", { class: "col", style: "gap:8px" },
        el("label", { class: "faint small row", style: "gap:6px;align-items:center" },
          "main", modelSel, efforts.main),
        el("label", { class: "faint small row", style: "gap:6px;align-items:center" },
          "tool-call", toolSel, efforts.tool_call),
        el("label", { class: "faint small row", style: "gap:6px;align-items:center" },
          "uncensored", uncSel, efforts.uncensored))),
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
    ...settingsSection("Budgets",
      "Optional ceilings. The per-reply limits bound one turn of the agent's work; the "
      + "whole-conversation cap bounds the entire thread. Blank keeps the default; -1 means unlimited.",
      budgetRow),
    ...settingsSection("Deliberation",
      "How much of the model's reasoning is written down as it works — more paper is easier to "
      + "follow but costs tokens.",
      delib.node),
    ...settingsSection("General rules",
      "The shared practices this conversation holds. They are woven into its recipe when it "
      + "is created, so pick them NOW — a rule bound afterwards does not govern the first "
      + "reply, which fires as soon as you send.",
      rulesHost),
    ...settingsSection("Connections",
      "Bind an OAuth account per provider so the first reply can already act as that "
      + "account, instead of hitting an unbound connection and having to ask. Connect the "
      + "accounts themselves in Settings \u2192 Connections.",
      connectionsCard({}, { onChange: (c) => { pickedConnections = c; } })),
    ...settingsSection("Permissions & capabilities",
      "What this conversation is allowed to do — enforced by the engine on every action. These "
      + "govern the first reply, which fires as soon as you start, so set them here; you can "
      + "adjust them afterward from the conversation header.",
      permsHost));
  setup.ontoggle = () => storage.set(SETUP_OPEN_KEY, setup.open ? "1" : "0");

  main.replaceChildren(
    el("div", { class: "page-head" }, el("div", {},
      el("h1", {}, "New conversation"))),
    // the primary action: the first message, an optional playbook, and start
    el("div", { class: "panel conv-new" },
      // the playbooks first, where a person looks before writing: picking one makes the
      // message box optional, which is what its placeholder then says
      pbSel.node,
      // what the picked playbook needs, under the card that was just clicked and above the
      // message box: it is read before the conversation is started, not after (D313)
      pbSetup.node,
      text,
      el("div", { class: "row mt", style: "gap:8px;flex-wrap:wrap" }, picker, admin.node, send)),
    setup);
  text.focus();
}
