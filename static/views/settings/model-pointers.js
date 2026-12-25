// Settings → the instance's MODEL POINTERS: which catalog model, at which effort, serves the
// scheduler's own calls, every routine that names no tool-call or uncensored model of its own, and
// context archival. Each is one control — a picker, an effort that belongs only to a named model,
// and a save that sends both.

import { api } from "/static/data/api.js";
import { effortSelect } from "/static/components/ui/model-picker.js";
import { act, el, toast } from "/static/lib/util.js";

/** A picker over the catalog. `blank` says what happens without a choice; without it one is
 *  required. A stored model the catalog lacks stays selected and marked, so a save cannot drop it
 *  unseen. */
function modelSelect(models, current, blank, attrs) {
  const names = models.map((m) => m.name);
  const sel = el("select", attrs,
    blank ? el("option", { value: "" }, blank) : null,
    names.map((name) => el("option", { value: name }, name)),
    current && !names.includes(current)
      ? el("option", { value: current }, `${current} (unavailable)`) : null);
  if (current || blank) sel.value = current || "";
  return sel;
}

/** The pointer panels in page order, from the settings payload. */
export function modelPointerPanels(d, reload) {
  const levels = d.effort_levels;
  return [
    systemPanel(d, reload),
    pointerPanel({ models: d.models, levels, reload,
      current: d.system_tool_call_model, currentEffort: d.system_tool_call_effort,
      title: "Fleet tool-call model", blank: "the system model", role: "tool-call",
      intro: ["The default for every routine's ", el("strong", {}, "tool-call"), " role — a model ",
        "call a util makes, a turn a run swaps down to cheap, and the claim ",
        "verifier's second opinion. A routine that names its own tool-call model still wins. ",
        "On the system model, a cheap turn costs what any other turn costs."],
      said: "fleet tool-call model" }),
    pointerPanel({ models: d.models, levels, reload,
      current: d.system_uncensored_model, currentEffort: d.system_uncensored_effort,
      title: "Fleet uncensored model", blank: "none · referral off", role: "uncensored",
      intro: ["The default for every routine's ", el("strong", {}, "uncensored"), " role — ",
        "where a turn a classifier refused is handed over. ",
        "A routine or conversation that names its own uncensored model still wins, and one set ",
        "to ", el("code", {}, "off"), " refers nothing. Never the system model: referring a ",
        "refusal to the censored default would only be refused again."],
      said: "fleet uncensored model" }),
    pointerPanel({ models: d.models, levels, reload,
      current: d.compaction_model, currentEffort: d.compaction_effort,
      title: "Context compaction model", blank: "Automatic", role: "compaction",
      intro: ["Builds navigable history in the background; does not change the foreground context window, main model, or observation compression. ",
        "Automatic uses tool-call (at that role's effort) when its window fits, otherwise the current main model. ",
        "An unavailable or too-small dedicated model falls back with a recorded reason. ",
        "If archival fails, the deterministic digest and full transcript remain."],
      said: "compaction model" }),
  ];
}

/** One optional pointer; `role` names its route and its save button. */
function pointerPanel({ models, levels, reload, current, currentEffort, title, blank, role, intro, said }) {
  const sel = modelSelect(models, current, blank, { "aria-label": title });
  const eff = effortSelect(levels, currentEffort,
    { "aria-label": title.replace(/ model$/, " effort") });
  const sync = () => { eff.disabled = !sel.value; };
  sel.addEventListener("change", sync);
  sync();
  const btn = el("button", { class: "btn small primary" }, `save ${role} model`);
  btn.onclick = () => act(btn, async () => {
    await api(`/api/settings/${role}-model`, { method: "PUT",
      body: { name: sel.value, effort: sel.value ? eff.value : "" } });
    toast(`${said} → ${sel.value || blank}`);
    await reload();
  });
  return el("div", { class: "panel mt" },
    el("div", { class: "small", style: "font-weight:600" }, title),
    el("p", { class: "muted small" }, ...intro),
    el("div", { class: "row" }, sel, el("label", { class: "small muted" }, "effort ", eff), btn));
}

/** The system model: the one pointer that is required, since nothing falls back beyond it. */
function systemPanel({ models, system_model: current, system_effort: effort, effort_levels: levels },
                     reload) {
  const panel = el("div", { class: "panel mt" },
    el("div", { class: "small", style: "font-weight:600" }, "System model"),
    el("div", { class: "muted small", style: "margin:2px 0 6px" },
      "The one fallback model for setup-time work that isn't a routine yet — the new-routine ",
      "clarify flow and workflow generation. Required before you can create routines. ",
      "Each routine then picks its own ", el("strong", {}, "main"), " / ",
      el("strong", {}, "tool-call"), " models on its page (children run main by default) — ",
      "any role a routine leaves unset falls back to this system model, at the effort the routine sets ",
      "for that role, else at the effort chosen here. (A model may also name its ",
      "own per-model ", el("strong", {}, "fallbacks"), " above — a separate hard-failure failover chain.)"));
  if (!models.length) {
    panel.append(el("div", { class: "muted small" }, "add a model above first"));
    return panel;
  }
  const sel = modelSelect(models, current, "", {});
  const eff = effortSelect(levels, effort, { "aria-label": "System model effort" });
  const btn = el("button", { class: "btn small primary" }, current ? "update" : "set");
  btn.onclick = () => act(btn, async () => {
    await api("/api/settings/system-model", { method: "PUT",
      body: { name: sel.value, effort: eff.value } });
    toast(`system model → ${sel.value}${eff.value ? ` (effort ${eff.value})` : ""}`);
    await reload();
  });
  panel.append(el("div", { class: "row", style: "margin:5px 0" },
    el("span", { class: "ref-tag", style: "min-width:100px;text-align:center" }, "system"), sel,
    el("label", { class: "small muted" }, "effort ", eff), btn));
  return panel;
}
