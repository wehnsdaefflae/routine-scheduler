// Settings → the MODEL CATALOG: named entries, each binding one model id to one endpoint with its
// own attributes. Routines and conversations pick an entry by name. A context window or an output
// limit belongs to that ROUTE — the model on that endpoint — so every figure is shown with where it
// came from. Reasoning effort is no attribute of an entry: it is chosen where the model is used.

import { api } from "/static/data/api.js";
import { addFold, editFold, field } from "/static/views/settings/fields.js";
import { modelForm, windowSource } from "/static/views/settings/model-form.js";
import { deleteButton, savedToast } from "/static/views/settings/panel.js";
import { act, el, toast } from "/static/lib/util.js";

export function modelCatalog({ endpoints, models, listings, reload }) {
  const ctx = { endpoints, models, listings, reload };
  return el("div", { class: "panel mt" },
    el("div", { class: "small", style: "font-weight:600" }, "Models"),
    el("div", { class: "muted small", style: "margin:2px 0 6px" },
      "Named models bound to an endpoint. Each entry carries its OWN multimodality, temperature ",
      "and limits — one endpoint serves many models, and the same model may have another context ",
      "window on another endpoint. Routines and conversations pick a ",
      "model by name, and reasoning effort per role (on the routine page, or per conversation) — ",
      "never on the model."),
    !endpoints.length ? el("div", { class: "muted small" }, "add an endpoint above first") : [
      models.length ? null : el("div", { class: "muted small" }, "no models yet — add one below."),
      ...models.map((m) => modelCard(m, ctx)),
      addModelForm(ctx)]);
}

/** Ask the endpoint for its ids when the form is first OPENED: the page holds one form per entry. */
function asksWhenOpened(fold, form) {
  let asked = false;
  fold.addEventListener("toggle", () => {
    if (!fold.open || asked) return;
    asked = true;
    form.askIds();
  });
  return fold;
}

/** An entry's name, its route, and what is worth knowing at a glance. */
function modelHeading(m) {
  const badge = (on, glyph, title) => (on ? el("span", { class: "chip bare", title }, glyph) : null);
  const warning = (text, label) => (text
    ? el("span", { class: "chip partial", style: "margin-left:6px", title: text }, label) : null);
  const source = windowSource(m);
  return el("div", {}, el("strong", {}, m.name), " ",
    el("span", { class: "muted small" }, `${m.endpoint} / ${m.model}`), " ",
    badge(m.multimodal_effective, "👁", "sees images/PDFs natively"),
    badge(m.audio, "🎧", "takes audio input natively"),
    badge(m.video, "🎬", "takes video input natively"),
    m.fallbacks.length
      ? el("span", { class: "muted small", title: "failover order on hard provider errors" },
        ` ⇢ ${m.fallbacks.join(" ⇢ ")}`) : null,
    warning(m.max_tokens_warning, "⚠ max_tokens"),
    warning(m.window_warning, "⚠ window"),
    el("span", { class: "muted small", style: "margin-left:8px", title: source.hint },
      `${(m.window.context_tokens || 0).toLocaleString()} tok · ${source.word}`));
}

function modelCard(m, { endpoints, models, listings, reload }) {
  const url = `/api/settings/models/${encodeURIComponent(m.name)}`;
  const form = modelForm(m, { endpoints, models, listings });
  const btn = el("button", { class: "btn small primary" }, "save changes");
  btn.onclick = () => act(btn, async () => {
    const body = form.body(m.name);
    if (!body.model) { toast("enter a model id"); return; }
    savedToast(await api(url, { method: "PUT", body }), `${m.name}: updated`);
    await reload();
  });
  return el("div", { class: "panel mt", style: "background:var(--deck-2)" },
    el("div", { class: "row spread" }, modelHeading(m),
      deleteButton({ path: url, ask: `Delete model "${m.name}"?`,
        said: `model ${m.name} deleted`, reload })),
    asksWhenOpened(editFold(form.node, el("div", { class: "row mt" }, btn)), form));
}

function addModelForm({ endpoints, models, listings, reload }) {
  const nameIn = el("input", { type: "text", placeholder: "name (e.g. gpt-4o)" });
  const form = modelForm(null, { endpoints, models, listings });
  const btn = el("button", { class: "btn primary" }, "add model");
  btn.onclick = () => act(btn, async () => {
    const name = nameIn.value.trim();
    if (!name) { toast("name it"); return; }
    const body = form.body(name);
    if (!body.model) { toast("enter a model id"); return; }
    savedToast(await api("/api/settings/models", { method: "POST", body }), `model ${name} added`);
    await reload();
  });
  return asksWhenOpened(addFold("+ add model",
    el("div", { class: "field-row mt" }, field("name", nameIn)),
    form.node,
    el("div", { class: "muted small", style: "margin-top:4px" },
      "multimodal = default lets the endpoint kind decide (on for anthropic, off for openai). ",
      "audio in / video in are per-model opt-ins with no default — they also need an endpoint whose wire carries the modality (the openai wire takes audio; anthropic takes neither). ",
      "Blank context and output limits use provider metadata, then endpoint defaults. ",
      "The context window includes input and output; max_tokens reserves output tokens. ",
      "fallbacks = other catalog models, tried in the order shown when this model's provider fails hard."),
    el("div", { class: "row mt" }, btn)), form);
}
