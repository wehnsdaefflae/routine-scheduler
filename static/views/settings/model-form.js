// The fields of one model catalog entry, for its card and for the add form. A blank limit is the
// normal state — the figure is discovered for the entry's endpoint — so each blank field shows the
// figure in force and where it came from, not an invitation to guess a number.

import { choice, field, numberOrNull, temperatureHint } from "/static/views/settings/fields.js";
import { modelIdPicker } from "/static/views/settings/model-id-picker.js";
import { el } from "/static/lib/util.js";

//: The server's `window_source`: `word` for the figure's label, `hint` for its tooltip.
const WINDOW_SOURCE = {
  openrouter: { word: "from openrouter",
    hint: "read from OpenRouter's own /models listing — leave blank to track it" },
  nanogpt: { word: "from nano-gpt",
    hint: "read from Nano-GPT's own model listing — leave blank to track it" },
  openai: { word: "from the provider",
    hint: "read from the provider's /models listing — leave blank to track it" },
  cliproxy: { word: "from the subscription plan",
    hint: "read from CLIProxyAPI's model catalog for the subscription plan this gateway route signs in with — leave blank to track it" },
  table: { word: "from the built-in table",
    hint: "Anthropic's own API; a built-in table supplies the window" },
  endpoint: { word: "endpoint fallback",
    hint: "no provider figure for this model id — the endpoint's own default applies" },
  floor: { word: "engine fallback",
    hint: "no provider figure for this model id — the engine floor applies" },
  config: { word: "set by hand",
    hint: "set by hand here, which overrides what the provider reports" },
};

/** Where the entry's context window came from; `m` is null for one not saved yet. */
export const windowSource = (m) =>
  WINDOW_SOURCE[m?.window.window_source] || { word: "inherit", hint: "" };

//: Whether a model sees images: null leaves it to the endpoint's kind.
const MULTIMODAL = { default: null, on: true, off: false };

/** `{ node, askIds(), body(name) }` for the entry `m`, or for a new one (null). `askIds` fills the
 *  id field from the chosen endpoint; `body` is the whole row as a save sends it. */
export function modelForm(m, { endpoints, models, listings }) {
  const source = windowSource(m);
  const inForce = (n) => (n || 0).toLocaleString();
  const endpointSel = choice(endpoints.map((e) => e.name), m?.endpoint);
  const modelId = modelIdPicker({ listings, value: m?.model, placeholder: "model id (e.g. openai/gpt-4o)" });
  const askIds = () => modelId.setEndpoint(endpointSel.value);
  endpointSel.onchange = askIds;
  const multimodalSel = choice(Object.keys(MULTIMODAL),
    Object.keys(MULTIMODAL).find((k) => MULTIMODAL[k] === (m?.multimodal ?? null)));
  const audioIn = optIn("AUDIO", m?.audio), videoIn = optIn("VIDEO", m?.video);
  const ctxIn = el("input", { type: "number", value: m?.context_tokens ?? "", title: source.hint,
    placeholder: `${source.word} (${inForce(m?.context_effective)})` });
  const tempIn = el("input", { type: "number", step: "0.1", value: m?.temperature ?? "",
    placeholder: "inherit" });
  const maxIn = el("input", { type: "number", value: m?.max_tokens ?? "",
    placeholder: `inherit (${inForce(m?.max_tokens_effective)})` });
  const fallbacks = fallbackPicker(m?.fallbacks || [],
    models.map((x) => x.name).filter((name) => name !== m?.name));
  const noteIn = el("input", { type: "text", value: m?.note || "",
    title: "advice for a run choosing a model — returned by list_models, read by nothing else",
    placeholder: "when to use this model (optional) — e.g. cheap and blunt; the only one here with vision" });

  const node = el("div", {},
    el("div", { class: "field-row mt" }, field("endpoint", endpointSel), field("model id", modelId.node)),
    el("div", { class: "field-row" },
      field("multimodal", multimodalSel), field("audio in", audioIn), field("video in", videoIn),
      field("Context window (tokens)", ctxIn), field("temperature", tempIn, temperatureHint())),
    el("div", { class: "field-row" },
      field("max_tokens (output)", maxIn), field("fallbacks (failover order)", fallbacks.node)),
    // a row of its own: it holds a sentence, which a shared row would squeeze to a few words
    el("div", { class: "field-row" }, field("when to use (for a run choosing a model)", noteIn)));

  const body = (name) => ({
    name, endpoint: endpointSel.value, model: modelId.value(),
    multimodal: MULTIMODAL[multimodalSel.value], audio: audioIn.checked, video: videoIn.checked,
    context_tokens: numberOrNull(ctxIn), temperature: numberOrNull(tempIn),
    max_tokens: numberOrNull(maxIn), fallbacks: fallbacks.value(), note: noteIn.value.trim() });
  return { node, askIds, body };
}

/** A modality the model must be opted in to: no endpoint kind implies it. */
function optIn(modality, on) {
  return el("input", { type: "checkbox", checked: Boolean(on),
    title: `this model takes ${modality} input natively (needs an endpoint whose wire carries it)` });
}

/** An ordered list of OTHER catalog models, which is the failover sequence. A name the catalog no
 *  longer holds is kept and marked, so opening a card drops nothing. */
function fallbackPicker(current, others) {
  const chosen = [...current];
  const node = el("div", { class: "row", style: "flex-wrap:wrap;gap:4px;align-items:center" });

  function step(name, i) {
    const known = others.includes(name);
    const drop = el("button", { class: "btn small", title: `remove ${name}`,
      onclick: () => { chosen.splice(i, 1); paint(); } }, "×");
    return el("span", { class: known ? "ref-tag" : "chip partial",
      title: known ? "failover step" : `${name} is not in the catalog — it will be refused on save` },
      `${i + 1}. ${name}`, drop);
  }

  function paint() {
    node.replaceChildren(...chosen.map(step));
    const left = others.filter((name) => !chosen.includes(name));
    if (left.length) {
      const add = el("select", { "aria-label": "add a fallback model" },
        el("option", { value: "" }, chosen.length ? "+ then try…" : "+ add a fallback"),
        left.map((name) => el("option", { value: name }, name)));
      add.onchange = () => { if (add.value) { chosen.push(add.value); paint(); } };
      node.append(add);
    } else if (!chosen.length) {
      node.append(el("span", { class: "muted small" }, "no other catalog model to fall back to"));
    }
  }

  paint();
  return { node, value: () => [...chosen] };
}
