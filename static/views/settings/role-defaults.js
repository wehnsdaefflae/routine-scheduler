// Settings → the fleet-wide ROLE DEFAULTS and the compaction model: single-name pointers into the
// model catalog, each with the effort it runs at. A routine that names its own model for a role
// still wins; these answer for every routine that leaves the role unset.
//
// One builder, because the three panels are one control — a model picker whose blank option
// says what the engine does without it, an effort that belongs only to a named model (the server
// drops it when the name is blank), and a save that PUTs both — and differ only in their words.

import { api } from "/static/data/api.js";
import { effortSelect } from "/static/views/settings/common.js";
import { act, el, toast } from "/static/lib/util.js";

function pointerEditor({ models, current, currentEffort, effortLevels, reload, title, blank,
                         route, button, toastName, intro, keepUnavailable = false }) {
  const sel = el("select", { "aria-label": title },
    el("option", { value: "" }, blank),
    ...models.map((m) => el("option", { value: m.name }, m.name)));
  if (keepUnavailable && current && !models.some((m) => m.name === current))
    sel.append(el("option", { value: current }, `${current} (unavailable)`));
  sel.value = current || "";
  const eff = effortSelect(effortLevels, currentEffort, title.replace(/ model$/, " effort"));
  const sync = () => { eff.disabled = !sel.value; };
  sel.addEventListener("change", sync); sync();
  const save = el("button", { class: "btn small primary" }, button);
  save.onclick = () => act(save, async () => {
    await api(route, { method: "PUT", body: { name: sel.value, effort: sel.value ? eff.value : "" } });
    toast(`${toastName} → ${sel.value || blank}`); await reload();
  });
  return el("div", { class: "panel mt" },
    el("div", { class: "small", style: "font-weight:600" }, title),
    el("p", { class: "muted small" }, ...intro),
    el("div", { class: "row" }, sel, el("label", { class: "small muted" }, "effort ", eff), save));
}

/** The tool-call default (D230), the uncensored default and the compaction model, in page order. */
export function roleDefaultPanels({ models, toolCallModel, toolCallEffort, uncensoredModel,
                                    uncensoredEffort, compactionModel, compactionEffort,
                                    effortLevels, reload }) {
  const common = { models, effortLevels, reload };
  return [
    pointerEditor({ ...common, current: toolCallModel, currentEffort: toolCallEffort,
      title: "Fleet tool-call model", blank: "the system model",
      route: "/api/settings/tool-call-model", button: "save tool-call model",
      toastName: "fleet tool-call model",
      intro: ["The default for every routine's ", el("strong", {}, "tool-call"), " role — the ",
        el("code", {}, "llm"), " action, a turn a run swaps down to cheap, and the claim ",
        "verifier's second opinion. A routine that names its own tool-call model still wins. ",
        "Leave it on the system model and nothing changes: that is what every routine did ",
        "before, which is also why a cheap turn saved nothing."] }),
    pointerEditor({ ...common, current: uncensoredModel, currentEffort: uncensoredEffort,
      title: "Fleet uncensored model", blank: "none · referral off",
      route: "/api/settings/uncensored-model", button: "save uncensored model",
      toastName: "fleet uncensored model",
      intro: ["The default for every routine's ", el("strong", {}, "uncensored"), " role — ",
        "where a turn or ", el("code", {}, "llm"), " call a classifier refused is handed over. ",
        "A routine or conversation that names its own uncensored model still wins, and one set ",
        "to ", el("code", {}, "off"), " refers nothing. Never the system model: referring a ",
        "refusal to the censored default would only be refused again."] }),
    pointerEditor({ ...common, current: compactionModel, currentEffort: compactionEffort,
      title: "Context compaction model", blank: "Automatic", keepUnavailable: true,
      route: "/api/settings/compaction-model", button: "save compaction model",
      toastName: "compaction model",
      intro: ["Builds navigable history in the background; does not change the foreground context window, main model, or observation compression. ",
        "Automatic uses tool-call (at that role's effort) when its window fits, otherwise the current main model. ",
        "An unavailable or too-small dedicated model falls back with a recorded reason. ",
        "If archival fails, the deterministic digest and full transcript remain."] }),
  ];
}
