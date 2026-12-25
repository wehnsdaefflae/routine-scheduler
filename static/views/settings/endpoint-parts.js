// What a chat endpoint's card and a decision endpoint's card have in common: which credential is
// in use, the field that replaces the inline key, and the live test. A key's VALUE is never shown:
// the server sends only where the live one comes from.

import { takeSecret } from "/static/views/settings/panel.js";
import { act, el, toast } from "/static/lib/util.js";

/** Which rung of the credential ladder (inline, secret, env file) is live, with a warning when an
 *  inline key hides a secret: editing that secret would change nothing. */
export function credentialLine({ key_source: src }) {
  const line = el("div", { class: "small", style: "margin-top:4px" }, "credential in use: ");
  if (src.source === "inline") {
    line.append("inline key (saved on this endpoint)");
    if (src.shadowed_secret) {
      line.append(el("span", { style: "color:var(--warn)" },
        ` — ⚠ shadows secret ${src.var}: the inline key wins; delete it to use the secret`));
    }
  } else if (src.source === "secret") {
    line.append(el("span", { style: "color:var(--ok)" }, `secret ${src.var} ✓`),
      el("span", { class: "muted" }, " (Settings → Secrets)"));
  } else if (src.source === "env_file") {
    line.append(`env file ${src.env_file} (${src.var})`);
  } else if (src.keyless_ok) {
    line.append(el("span", { class: "muted" },
      `none — fine for keyless local backends (vLLM); otherwise set ${src.var || "a key"} in Secrets`));
  } else {
    line.append(el("span", { style: "color:var(--err)" },
      `✗ missing — paste one below${src.var ? ` or set ${src.var} in Secrets` : ""}`));
  }
  return line;
}

/** The field that replaces the endpoint's inline key; `save(key)` sends it. `label` names the
 *  credential as `[what it is, how to ask for it]`. */
export function keyRow(ep, [name, asked], save) {
  const input = el("input", { type: "password", style: "flex:1",
    placeholder: ep.has_inline_key ? `${name} set ✓ — paste to replace`
      : `paste ${asked} (or set ${ep.key_var || "its key_var"} in Secrets)` });
  const btn = el("button", { class: "btn small primary" }, "save key");
  btn.onclick = () => act(btn, async () => {
    if (!input.value.trim()) { toast("paste a key first"); return; }
    await save(takeSecret(input).trim());
  });
  return el("div", { class: "row mt" }, input, btn);
}

/** Ask a model one live question and paint the answer into `box`; `ask` resolves the node. */
export async function runTest(btn, box, busyText, ask) {
  const line = (cls, text) => el("div", { class: `test-result${cls}` }, text);
  btn.disabled = true;
  box.replaceChildren(line("", busyText));
  try { box.replaceChildren(await ask()); }
  catch (err) { box.replaceChildren(line(" bad", `✗ ${err.message}`)); }
  btn.disabled = false;
}
