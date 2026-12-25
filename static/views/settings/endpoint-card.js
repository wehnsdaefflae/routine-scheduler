// One LLM endpoint's card — its credential, a live test, the account balance, the editor — and the
// form that adds one. The name is the identity and never changes. What an endpoint says about
// tokens and temperature is a FALLBACK for catalog models that leave theirs unset.

import { api } from "/static/data/api.js";
import { credentialLine, keyRow, runTest } from "/static/views/settings/endpoint-parts.js";
import { addFold, choice, editFold, field, numberOrNull, temperatureHint }
  from "/static/views/settings/fields.js";
import { modelIdPicker } from "/static/views/settings/model-id-picker.js";
import { deleteButton, savedToast } from "/static/views/settings/panel.js";
import { act, el, toast } from "/static/lib/util.js";

// Each kind needs a DIFFERENT credential, spelled out so that a gateway's client key and a
// provider's metered key are not taken for one another. `key` is keyRow's label.
const KIND = {
  openai: { title: "OpenAI-compatible API (OpenRouter, Featherless, vLLM, …)", key: "API key",
    hint: "Needs an API key — paste it below, or set its key_var in Secrets. Setup guide: Help → endpoints." },
  anthropic: { title: "Anthropic-compatible Messages API", key: "API or proxy client key",
    hint: "Direct Anthropic uses a metered API key. A gateway route uses the gateway's own client key." },
};
const KINDS = Object.keys(KIND);
const SCHEMA_MODES = ["json_schema", "none"];
//: Providers whose balance the server can read, by a part of their base URL.
const WITH_CREDITS = ["openrouter", "nano-gpt.com"];

const contextInput = (value = null) => el("input", { type: "number", min: "1", value,
  placeholder: "blank: the server's default" });
/** The fallback window as a save sends it: left out when blank, so the default stays the
 *  server's to state. */
const contextField = (input) =>
  (Number(input.value) > 0 ? { context_tokens: Number(input.value) } : {});

export function endpointCard(ep, { listings, reload }) {
  const kind = KIND[ep.kind];
  const url = `/api/settings/endpoints/${encodeURIComponent(ep.name)}`;
  // what the endpoint serves may change with its address or key, so its listing is asked anew
  const changed = () => { listings.forget(ep.name); return reload(); };
  const save = async (body, said) => {
    savedToast(await api(url, { method: "PUT", body: { name: ep.name, ...body } }), said);
    await changed();
  };
  return el("div", { class: "panel mt" },
    el("div", { class: "row spread" },
      el("div", {}, el("strong", {}, ep.name), " ", el("span", { class: "chip bare" }, ep.kind), " ",
        el("span", { class: "muted small" }, ep.base_url || "")),
      deleteButton({ path: url, ask: `Delete endpoint "${ep.name}"?`,
        said: `endpoint ${ep.name} deleted`, reload: changed })),
    el("div", { class: "small" }, kind.title),
    el("div", { class: "muted small", style: "margin-bottom:2px" }, kind.hint),
    credentialLine(ep),
    creditsLine(ep, url),
    // the key goes with the fields a save would clear if it left them out
    keyRow(ep, [kind.key, kind.key], (key) => save({
      kind: ep.kind, base_url: ep.base_url || "", key_env_file: ep.key_env_file || "",
      key_var: ep.key_var || "", schema_mode: ep.schema_mode, context_tokens: ep.context_tokens,
      api_key: key }, `${ep.name}: key saved`)),
    ...liveTest(ep, url, listings),
    editor(ep, save));
}

/** The account balance, asked per card, for the providers that expose one. */
function creditsLine(ep, url) {
  const line = el("div", { class: "small muted", style: "margin-top:4px" });
  if (!WITH_CREDITS.some((part) => (ep.base_url || "").includes(part))) return line;
  line.textContent = "credits: checking…";
  api(`${url}/credits`).then((c) => {
    if (!c.supported) { line.replaceChildren(); return; }
    const detail = c.total != null ? ` (used $${c.used.toFixed(2)} of $${c.total.toFixed(2)})` : "";
    line.replaceChildren(
      c.ok ? el("span", { style: "color:var(--ok)" }, `$${c.remaining.toFixed(2)} remaining${detail}`)
        : el("span", {}, `credits unavailable — ${c.error}`),
      ...(c.manage_url ? [" · ", el("a", { href: c.manage_url, target: "_blank", rel: "noopener" },
        "manage credits ↗")] : []));
  }).catch(() => line.replaceChildren());
  return line;
}

function liveTest(ep, url, listings) {
  const modelId = modelIdPicker({ listings, placeholder: "model id (e.g. opus)", label: "model to test" });
  modelId.setEndpoint(ep.name);
  const box = el("div", {});
  const btn = el("button", { class: "btn small" }, "test");
  btn.onclick = () => {
    const model = modelId.value();
    if (!model) { toast("enter a model id to test"); return; }
    runTest(btn, box, "calling the model…", async () =>
      testResult(await api(`${url}/test`, { method: "POST", body: { model } })));
  };
  return [el("div", { class: "row mt", style: "align-items:flex-start" }, modelId.node, btn), box];
}

/** Everything the test reports: latency, the schema verdict, the parsed answer, the raw error. */
function testResult(r) {
  if (!r.ok) {
    return el("div", { class: "test-result bad" },
      `✗ call failed${r.auth ? " (looks like an auth problem — check the key/token)" : ""}\n`,
      r.hint ? el("span", { "data-test-hint": true }, `${r.hint}\n`) : null,
      el("span", { class: "dim" }, r.error || "no detail"));
  }
  return el("div", { class: `test-result ${r.schema_ok ? "ok" : "bad"}` },
    r.schema_ok ? `✓ ok — ${r.latency_ms}ms · schema respected · answer=${r.answer}`
      : `✗ replied in ${r.latency_ms}ms but VIOLATED the schema — `
        + "the model returned unparseable output; try another schema_mode or a stronger model",
    r.usage?.in || r.usage?.out
      ? el("span", { class: "dim" }, `  ·  ${r.usage.in || 0} in / ${r.usage.out || 0} out tok`) : null);
}

function editor(ep, save) {
  const kindSel = choice(KINDS, ep.kind);
  const schemaSel = choice(SCHEMA_MODES, ep.schema_mode);
  const baseIn = el("input", { type: "text", value: ep.base_url || "", placeholder: "https://host/v1" });
  const keyVarIn = el("input", { type: "text", value: ep.key_var || "", placeholder: "KEY_VAR in Secrets (optional)" });
  const keyEnvIn = el("input", { type: "text", value: ep.key_env_file || "", placeholder: "path to an env file (optional)" });
  const ctxIn = contextInput(ep.context_tokens);
  const tempIn = el("input", { type: "number", step: "0.1", value: ep.temperature ?? "", placeholder: "provider default" });
  const maxIn = el("input", { type: "number", value: ep.max_tokens ?? "", placeholder: "blank: the server's default" });
  const extraIn = ep.kind !== "openai" ? null
    : el("textarea", { class: "code", rows: "3", style: "width:100%",
      placeholder: '{"provider": {"ignore": ["…"]}}' },
      ep.extra_body ? JSON.stringify(ep.extra_body, null, 2) : "");
  const btn = el("button", { class: "btn small primary" }, "save changes");
  btn.onclick = () => act(btn, async () => {
    const body = {
      kind: kindSel.value, base_url: baseIn.value.trim(), key_env_file: keyEnvIn.value.trim(),
      key_var: keyVarIn.value.trim(), schema_mode: schemaSel.value, ...contextField(ctxIn),
      temperature: numberOrNull(tempIn), max_tokens: numberOrNull(maxIn) };
    if (extraIn) {
      const raw = extraIn.value.trim();
      try { body.extra_body = raw ? JSON.parse(raw) : {}; }
      catch { toast("extra_body must be valid JSON", 4000, { error: true }); return; }
    }
    await save(body, `${ep.name}: updated`);
  });
  return editFold(
    el("div", { class: "field-row mt" }, field("kind", kindSel), field("base_url", baseIn)),
    el("div", { class: "field-row" }, field("key_var (Secrets)", keyVarIn),
      field("key_env_file", keyEnvIn), field("schema_mode", schemaSel)),
    el("div", { class: "field-row" }, field("Context window (tokens, fallback)", ctxIn),
      field("temperature (default)", tempIn, temperatureHint()),
      field("max_tokens (default)", maxIn)),
    extraIn ? el("div", { style: "margin-top:6px" }, el("div", { class: "field" },
      el("span", {}, "extra_body (JSON — merged into every request)"), extraIn)) : null,
    el("div", { class: "row" }, btn));
}

export function addEndpointForm({ listings, reload }) {
  const nameIn = el("input", { type: "text", placeholder: "name (e.g. openrouter)" });
  const kindSel = choice(KINDS);
  const baseIn = el("input", { type: "text", placeholder: "https://host/v1" });
  const keyVarIn = el("input", { type: "text", placeholder: "KEY_VAR in Secrets (optional)" });
  const schemaSel = choice(SCHEMA_MODES);
  const ctxIn = contextInput();
  const hint = el("div", { class: "muted small" });
  const sayKind = () => {
    const kind = KIND[kindSel.value];
    hint.textContent = `${kind.title} — ${kind.hint}`;
  };
  kindSel.onchange = sayKind;
  sayKind();
  const btn = el("button", { class: "btn primary" }, "add endpoint");
  btn.onclick = () => act(btn, async () => {
    const name = nameIn.value.trim();
    if (!name) { toast("name it"); return; }
    savedToast(await api("/api/settings/endpoints", { method: "POST", body: {
      name, kind: kindSel.value, base_url: baseIn.value.trim(), key_var: keyVarIn.value.trim(),
      schema_mode: schemaSel.value, ...contextField(ctxIn) } }),
      `endpoint ${name} added — set its ${KIND[kindSel.value].key} on its card, then add a model`);
    listings.forget(name);   // the name may have been another endpoint's a moment ago
    await reload();
  });
  return addFold("+ add endpoint",
    el("div", { class: "field-row mt" }, field("name", nameIn), field("kind", kindSel)),
    hint,
    el("div", { class: "field-row mt" }, field("base_url", baseIn),
      field("key_var (Secrets)", keyVarIn), field("schema_mode", schemaSel),
      field("Context window (tokens, fallback)", ctxIn)),
    el("div", { class: "row" }, btn));
}
