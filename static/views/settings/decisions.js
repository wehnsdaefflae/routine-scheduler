// Settings → Decision endpoints: the catalog of decision models (docs/decision-models.md). One
// answers a typed question with probabilities over the answers it was offered, never text, so it has
// endpoints and models of its own beside the chat ones, and no chat role can pick one.

import { api } from "/static/data/api.js";
import { uncatalogedOption } from "/static/components/ui/model-picker.js";
import { credentialLine, keyRow, runTest } from "/static/views/settings/endpoint-parts.js";
import { addFold, choice, editFold, field } from "/static/views/settings/fields.js";
import { deleteButton, panelSection, savedToast } from "/static/views/settings/panel.js";
import { act, el, toast } from "/static/lib/util.js";

//: The wire protocols the server speaks, each in words.
const PROTOCOL = {
  systemone: "System One protocol (Jev) — POST {base}/systemone, text; images where the server reads them",
};
const PROTOCOLS = Object.keys(PROTOCOL);

//: Known providers: picking one fills the form. `key_var` names the Secrets entry the key is read
//: from, so an OpenRouter key stored for a chat endpoint serves here too.
const PRESETS = [
  { id: "openrouter", label: "Jev via OpenRouter (typesafe/jev-1.13)", protocol: "systemone",
    base_url: "https://openrouter.ai/api/v1", key_var: "OPENROUTER_API_KEY",
    model: "typesafe/jev-1.13" },
  { id: "typesafe", label: "Jev direct from TypeSafe (jev-latest)", protocol: "systemone",
    base_url: "https://api.typesafe.ai/v1", key_var: "TYPESAFE_API_KEY", model: "jev-latest" },
  { id: "gateway", label: "System One through a gateway or local-model-server (Otari, llama-server)",
    protocol: "systemone", base_url: "http://host:4000/api/v1", key_var: "", model: "" },
];

export function renderDecisions(view) {
  view.append(el("div", { class: "set-desc muted small" },
    "Decision models answer a typed question — yes/no, a choice, a score — with probabilities ",
    "over the answers offered, never text. Routines reach them through a util, and are told ",
    "about them only once a model is configured here."));
  return panelSection(view, "/api/settings/decisions", ["50%", "100%", "80%"], (box, d, reload) => {
    box.replaceChildren(...[
      ...d.endpoints.map((ep) => endpointCard(ep, reload)),
      d.endpoints.length ? null
        : el("div", { class: "muted small" }, "no decision endpoints yet — add one below."),
      addEndpointForm(reload),
      el("div", { class: "kicker", style: "margin-top:16px" }, "Decision models"),
      ...d.models.map((m) => modelCard(m, d, reload)),
      d.endpoints.length ? addModelForm(d.endpoints, reload) : null,
      d.models.length ? defaultsEditor(d, reload) : null,
    ].filter(Boolean));
  }, { cls: null });
}

function endpointCard(ep, reload) {
  const url = `/api/settings/decision-endpoints/${encodeURIComponent(ep.name)}`;
  // a save replaces the whole endpoint, so it sends what is stored under what changed
  const save = async (changes, said) => {
    savedToast(await api(url, { method: "PUT", body: { name: ep.name, protocol: ep.protocol,
      base_url: ep.base_url || "", key_var: ep.key_var || "", key_env_file: ep.key_env_file || "",
      timeout_s: ep.timeout_s, ...changes } }), said);
    await reload();
  };
  const protoSel = choice(PROTOCOLS, ep.protocol);
  const baseIn = el("input", { type: "text", value: ep.base_url || "", placeholder: ep.default_base_url });
  const keyVarIn = el("input", { type: "text", value: ep.key_var || "" });
  const timeoutIn = el("input", { type: "number", min: "5", max: "3600", value: ep.timeout_s });
  const btn = el("button", { class: "btn small primary" }, "save changes");
  btn.onclick = () => act(btn, () => save({
    protocol: protoSel.value, base_url: baseIn.value.trim(), key_var: keyVarIn.value.trim(),
    timeout_s: Number(timeoutIn.value) || ep.timeout_s }, `${ep.name}: updated`));
  return el("div", { class: "panel mt", "data-decision-endpoint": ep.name },
    el("div", { class: "row spread" },
      el("div", {}, el("strong", {}, ep.name), " ", el("span", { class: "chip bare" }, ep.protocol), " ",
        el("span", { class: "muted small" }, ep.base_url || `${ep.default_base_url} (default)`)),
      deleteButton({ path: url, ask: `Delete decision endpoint "${ep.name}"?`,
        said: `decision endpoint ${ep.name} deleted`, reload })),
    el("div", { class: "small" }, PROTOCOL[ep.protocol] || ep.protocol),
    credentialLine(ep),
    keyRow(ep, ["key", "a key"], (key) => save({ api_key: key }, `${ep.name}: key saved`)),
    editFold(
      el("div", { class: "field-row mt" }, field("protocol", protoSel), field("base_url", baseIn)),
      el("div", { class: "field-row" }, field("key_var (Secrets)", keyVarIn),
        field("timeout (s)", timeoutIn)),
      el("div", { class: "row" }, btn)));
}

function addEndpointForm(reload) {
  const presetSel = el("select", {}, el("option", { value: "" }, "choose a provider…"),
    PRESETS.map((p) => el("option", { value: p.id }, p.label)));
  const nameIn = el("input", { type: "text", placeholder: "name (e.g. openrouter-jev)" });
  const protoSel = choice(PROTOCOLS);
  const baseIn = el("input", { type: "text", placeholder: "blank: the protocol's vendor" });
  const keyVarIn = el("input", { type: "text", placeholder: "KEY_VAR in Secrets" });
  const hint = el("div", { class: "muted small" });
  const sayProtocol = () => { hint.textContent = PROTOCOL[protoSel.value]; };
  protoSel.onchange = sayProtocol;
  sayProtocol();
  presetSel.onchange = () => {
    const preset = PRESETS.find((p) => p.id === presetSel.value);
    if (!preset) return;
    nameIn.value ||= preset.id;
    protoSel.value = preset.protocol;
    baseIn.value = preset.base_url;
    keyVarIn.value = preset.key_var;
    sayProtocol();
  };
  const btn = el("button", { class: "btn primary" }, "add decision endpoint");
  btn.onclick = () => act(btn, async () => {
    const name = nameIn.value.trim();
    if (!name) { toast("name it"); return; }
    savedToast(await api("/api/settings/decision-endpoints", { method: "POST", body: {
      name, protocol: protoSel.value, base_url: baseIn.value.trim(),
      key_var: keyVarIn.value.trim() } }), `decision endpoint ${name} added — now add a model on it`);
    await reload();
  });
  return addFold("+ add decision endpoint",
    el("div", { class: "field-row mt" }, field("provider", presetSel), field("name", nameIn),
      field("protocol", protoSel)),
    hint,
    el("div", { class: "field-row mt" }, field("base_url", baseIn),
      field("key_var (Secrets)", keyVarIn)),
    el("div", { class: "row" }, btn));
}

function modelCard(m, d, reload) {
  const url = `/api/settings/decision-models/${encodeURIComponent(m.name)}`;
  const serves = [m.name === d.decision_model ? "default" : null,
    m.name === d.decision_media_model ? "default for images" : null].filter(Boolean);
  const box = el("div", {});
  const test = el("button", { class: "btn small" }, "test");
  test.onclick = () => runTest(test, box, "asking the model…",
    async () => probeResult(await api(`${url}/test`, { method: "POST" })));
  return el("div", { class: "panel mt", style: "background:var(--deck-2)", "data-decision-model": m.name },
    el("div", { class: "row spread" },
      el("div", {}, el("strong", {}, m.name), " ",
        el("span", { class: "muted small" }, `${m.endpoint} / ${m.model}`), " ",
        el("span", { class: "chip bare", title: m.images ? "takes images" : "text only" },
          m.images ? "text + images" : "text"),
        ...serves.map((label) => el("span", { class: "chip", style: "margin-left:6px" }, label))),
      el("div", { class: "row" }, test,
        deleteButton({ path: url, ask: `Delete decision model "${m.name}"?`,
          said: `decision model ${m.name} deleted`, reload }))),
    box);
}

/** The live probe's answer: the question has one obvious answer, so P(yes) must be the larger. */
function probeResult(r) {
  if (!r.ok) {
    return el("div", { class: "test-result bad" },
      `✗ call failed${r.auth ? " (looks like an auth problem — check the key)" : ""}\n`,
      el("span", { class: "dim" }, r.error || "no detail"));
  }
  if (r.refused) return el("div", { class: "test-result bad" }, `✗ the model refused the probe (${r.latency_ms}ms)`);
  const good = r.probability >= 0.5;
  return el("div", { class: `test-result ${good ? "ok" : "bad"}` },
    `${good ? "✓" : "✗"} ${r.latency_ms}ms · P(yes) = ${Number(r.probability).toFixed(3)} on a question whose answer is yes`,
    el("span", { class: "dim" }, `  ·  ${r.served_by}  ·  ${r.usage?.in || 0} in tok`));
}

function addModelForm(endpoints, reload) {
  const nameIn = el("input", { type: "text", placeholder: "name (e.g. jev)" });
  const endpointSel = choice(endpoints.map((ep) => ep.name));
  const modelIn = el("input", { type: "text", placeholder: "provider model id" });
  const inherit = el("option", { value: "" });
  const imagesSel = el("select", {}, inherit,
    el("option", { value: "true" }, "yes"), el("option", { value: "false" }, "no"));
  const followEndpoint = () => {
    const ep = endpoints.find((e) => e.name === endpointSel.value);
    const preset = PRESETS.find((p) => p.base_url === ep.base_url);
    if (preset?.model && !modelIn.value) modelIn.value = preset.model;
    // the protocol carries images; its default says whether its usual model reads them
    inherit.textContent = `protocol default (${ep.images_default ? "yes" : "no"})`;
  };
  endpointSel.onchange = followEndpoint;
  followEndpoint();
  const btn = el("button", { class: "btn primary" }, "add decision model");
  btn.onclick = () => act(btn, async () => {
    const name = nameIn.value.trim(), model = modelIn.value.trim();
    if (!name || !model) { toast("name it and give the model id"); return; }
    savedToast(await api("/api/settings/decision-models", { method: "POST", body: {
      name, endpoint: endpointSel.value, model,
      multimodal: imagesSel.value === "" ? null : imagesSel.value === "true" } }),
      `decision model ${name} added`);
    await reload();
  });
  return addFold("+ add decision model",
    el("div", { class: "field-row mt" }, field("name", nameIn), field("endpoint", endpointSel),
      field("model id", modelIn), field("takes images", imagesSel)),
    el("div", { class: "row" }, btn));
}

function defaultsEditor(d, reload) {
  const picker = (label, models, current) => {
    const sel = el("select", { "aria-label": label }, el("option", { value: "" }, "none"),
      models.map((m) => el("option", {}, m.name)),
      uncatalogedOption(current, models.map((m) => m.name), "not one it can use"));
    sel.value = current || "";
    return sel;
  };
  const textSel = picker("default decision model", d.models, d.decision_model);
  const mediaSel = picker("default for images", d.models.filter((m) => m.images),
    d.decision_media_model);
  const btn = el("button", { class: "btn small primary" }, "save defaults");
  btn.onclick = () => act(btn, async () => {
    savedToast(await api("/api/settings/decision-defaults", { method: "PUT", body: {
      decision_model: textSel.value, decision_media_model: mediaSel.value } }), "decision defaults saved");
    await reload();
  });
  return el("div", { class: "panel mt" },
    el("div", { class: "small", style: "font-weight:600" }, "Defaults"),
    el("div", { class: "muted small", style: "margin:2px 0 6px" },
      "What a typed question goes to when it names no model. One that carries images goes to the ",
      "image default; blank means the default, which must then take images."),
    el("div", { class: "field-row" }, field("default", textSel), field("default for images", mediaSel)),
    el("div", { class: "row" }, btn));
}
