// What a person may change on ONE run without touching its routine: the main role's model and effort,
// and the deliberation level. The engine re-reads them at each turn boundary; the durable values stay
// on the routine page.

import { api } from "/static/data/api.js";
import { deliberationControl } from "/static/components/settings/deliberation.js";
import { effortSelect } from "/static/components/ui/model-picker.js";
import { act, el, toast, toastError } from "/static/lib/util.js";

const foldHead = (text) => el("summary", { style: "cursor:pointer;color:var(--ink-2)" }, text);

/** `{ node, setModel(model) }`. `modelSpan` is the page's "model <name>" readout; `setModel` keeps it
 *  and the select on the model the run reports. An ended run keeps the switch: it arms the resume. */
export function createModelSwitch(runId, modelSpan) {
  const node = el("details", { class: "small" }, foldHead("⚙ switch model / effort"));
  let live = "";
  let select = () => {};   // puts the picker on `live`, once the catalog has been read

  api("/api/settings/models").then(({ models = [], effort_levels: levels = [] }) => {
    if (!models.length) return;
    const picker = { class: "tight", style: "width:auto;padding:3px 6px" };
    const model = el("select", { ...picker, "aria-label": "main model" },
      models.map((m) => el("option", { value: m.name }, m.name)));
    const effort = effortSelect(levels, "", { blank: "effort: keep", ...picker,
      "aria-label": "main reasoning effort", "data-effort-role": "main" });
    // the run reports its model as `endpoint/model`, the catalog lists names: either selects
    select = () => {
      const entry = models.find((m) => m.name === live
        || (m.endpoint && m.model && `${m.endpoint}/${m.model}` === live));
      if (entry) model.value = entry.name;
    };
    select();
    const go = el("button", { class: "btn small primary" }, "switch");
    go.onclick = async () => {
      const r = await act(go, () => api(`/api/runs/${runId}/model`, { method: "POST",
        body: { model: model.value, effort: effort.value } }));
      // the server says when: an ended run has no next turn, only a resume
      if (r) toast(`${r.switch} — takes effect ${r.when || "at the next turn"}`);
    };
    node.append(el("div", { class: "row mt", style: "gap:5px" }, model, effort, go));
  }).catch(() => { /* no catalog, no switch: the readout still names the model */ });

  return { node, setModel(model) {
    modelSpan.textContent = model ? `model ${model}` : "";
    // Every state event names the model. Only a CHANGED one moves the select: a repeat would undo
    // the choice a reader has made and not sent yet.
    if (!model || model === live) return;
    live = model;
    select();
  } };
}

/** `{ node, setLevel(level) }`: the run's deliberation level, sent as the slider is released. */
export function createDeliberationSwitch(runId) {
  const head = foldHead("⚙ deliberation");
  const say = (level) => { head.textContent = `⚙ deliberation: ${level}`; };
  const slider = deliberationControl("standard", { onCommit: async (level) => {
    try {
      const r = await api(`/api/runs/${runId}/deliberation`, { method: "POST", body: { level } });
      toast(`${r.switch} — takes effect next turn (this run)`);
      say(level);
    } catch (err) { toastError(err); }
  } });
  return {
    node: el("details", { class: "small" }, head, el("div", { class: "mt" }, slider.node)),
    setLevel(level) { slider.set(level); say(level); },
  };
}
