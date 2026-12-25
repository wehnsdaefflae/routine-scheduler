// Settings → Secrets: the one store of credentials. Values are WRITE-ONLY: the server never sends
// one, so the page shows names alone, and a value typed here leaves its field with the request that
// saves it. No value is kept as a form draft.

import { api } from "/static/data/api.js";
import { deleteButton, panelSection, partHead, rowTable, takeSecret }
  from "/static/views/settings/panel.js";
import { act, el, toast } from "/static/lib/util.js";

const BASE = "/api/settings/secrets";

export function renderSecrets(view) {
  return panelSection(view, BASE, ["60%", "90%"], (box, s, reload) => {
    const needed = s.needed || [];
    const declared = new Set(needed.map((n) => n.key));
    const others = s.keys.filter((key) => !declared.has(key));
    const form = valueForm(reload);
    box.replaceChildren(
      el("div", { class: "set-desc muted small" },
        "One store for every credential — each reaches only what declares or names it: a util, a ",
        "routine's script, an endpoint, a machine, a connection. Values are write-only — never shown back."),
      ...(needed.length ? [partHead("Needed by installed utils"),
        rowTable(neededRows(needed, { ask: form.ask, reload }))] : []),
      ...(others.length ? [partHead("Other secrets set"), rowTable(others.map((key) => el("tr", {},
        el("td", {}, key), el("td", { class: "muted" }, "••••••••"),
        el("td", {}, deleteSecret(key, reload)))))] : []),
      ...(needed.length || others.length ? []
        : [el("div", { class: "muted mt small" }, "no secrets set yet")]),
      form.node,
      ...mapsPart(s.maps || {}, needed, reload));
  });
}

const deleteSecret = (key, reload) => deleteButton({ path: `${BASE}/${encodeURIComponent(key)}`,
  ask: `Delete secret ${key}?`, reload });

//: The order the declared secrets are read in: what still needs the operator comes first.
const BUCKETS = [
  ["needs a value", (n) => !n.set && !n.optional],
  ["optional · unset", (n) => !n.set && n.optional],
  ["set", (n) => n.set],
];

/** The secrets the installed utils declare, by bucket; `ask(key)` opens the value form on one. */
function neededRows(needed, { ask, reload }) {
  return BUCKETS.flatMap(([label, match]) => {
    const rows = needed.filter(match);
    if (!rows.length) return [];
    return [el("tr", { class: "subhead" }, el("td", { colspan: "4" }, `${label} · ${rows.length}`)),
      ...rows.map((n) => neededRow(n, { ask, reload }))];
  });
}

function neededRow(n, { ask, reload }) {
  // the declaring util's own words: the one place that says what a structured secret looks like
  const format = n.doc || n.usage ? el("details", { class: "small", "data-secret-fmt": n.key },
    el("summary", { class: "muted", style: "cursor:pointer" }, "format / help"),
    el("pre", { style: "white-space:pre-wrap;font-size:11px;margin:4px 0;padding:6px 8px;background:var(--deck);border:1px solid var(--rule);border-radius:6px" },
      [n.usage, n.doc].filter(Boolean).join("\n\n"))) : null;
  // one that every declaring util can do without is not missing, so it does not warn
  const [colour, status] = n.set ? ["var(--ok)", "✓ set"]
    : n.optional ? ["var(--ink-2)", "optional"] : ["var(--warn)", "unset"];
  return el("tr", {},
    el("td", {}, el("div", { class: "mono" }, n.key), format),
    el("td", { class: "small inline", style: `color:${colour}`, "data-secret-status": n.key }, status),
    // the label stands in for the column head once a phone stacks the table
    el("td", { class: "muted small", "data-label": "needed by" }, n.utils.join(", ") || null),
    el("td", { class: "row-actions" }, n.set ? deleteSecret(n.key, reload)
      : el("button", { class: "btn small", onclick: () => ask(n.key) }, "set")));
}

/** `{ node, ask(key) }`: the form that sets one whole secret. */
function valueForm(reload) {
  const keyIn = el("input", { type: "text", placeholder: "KEY (e.g. CLAUDE_CODE_OAUTH_TOKEN)", style: "flex:1" });
  // A masked TEXTAREA, not a password input: that one strips the newlines out of a pasted SSH key.
  const valueIn = el("textarea", { placeholder: "value", rows: "1", "data-nopersist": true,
    style: "flex:1;resize:vertical;-webkit-text-security:disc" });
  const mask = el("button", { class: "btn small", type: "button" }, "show");
  mask.onclick = () => {
    const shown = mask.textContent === "hide";
    valueIn.style.webkitTextSecurity = shown ? "disc" : "none";
    mask.textContent = shown ? "show" : "hide";
  };
  const btn = el("button", { class: "btn small primary" }, "set");
  btn.onclick = () => act(btn, async () => {
    const key = keyIn.value.trim();
    if (!key || !valueIn.value) { toast("enter a KEY and a value"); return; }
    await api(BASE, { method: "PUT", body: { key, value: takeSecret(valueIn) } });
    toast(`${key} saved`);
    keyIn.value = "";
    await reload();
  });
  return {
    node: el("div", { class: "row mt" }, keyIn, valueIn, mask, btn),
    ask(key) { keyIn.value = key; valueIn.value = ""; valueIn.focus(); },
  };
}

/** The secrets that are JSON maps, managed one entry at a time: the entries beside the one being
 *  added are neither shown nor retyped. */
function mapsPart(maps, needed, reload) {
  const rows = Object.entries(maps).map(([key, names]) => el("div",
    { class: "row", style: "margin:4px 0;flex-wrap:wrap", "data-map": key },
    el("span", { class: "mono small", style: "min-width:130px" }, key),
    ...names.map((name) => deleteButton({ label: `${name} ✕`, title: `delete ${name}`,
      ask: `Delete entry “${name}” from ${key}?`, reload,
      path: `${BASE}/${encodeURIComponent(key)}/entry/${encodeURIComponent(name)}` }))));
  return [partHead("Multi-entry secrets (JSON maps)"),
    ...(rows.length ? rows : [el("div", { class: "muted small" },
      "none yet — add an entry below to start one (e.g. FTP_SOURCES)")]),
    el("datalist", { id: "secret-names" }, needed.map((n) => el("option", { value: n.key }))),
    entryForm(reload)];
}

function entryForm(reload) {
  const keyIn = el("input", { type: "text", placeholder: "secret (e.g. FTP_SOURCES)", style: "flex:1", list: "secret-names", "data-map-entry": "key" });
  const nameIn = el("input", { type: "text", placeholder: "entry name (e.g. grantsforbina)", style: "flex:1", "data-map-entry": "name" });
  const valueIn = el("textarea", { placeholder: '{"host": "…", "user": "…", "pass": "…"}', rows: "3", class: "tight", style: "width:100%", "data-map-entry": "value", "data-nopersist": true });
  const btn = el("button", { class: "btn small primary" }, "add / replace entry");
  btn.onclick = () => act(btn, async () => {
    const key = keyIn.value.trim(), name = nameIn.value.trim();
    if (!key || !name) { toast("enter a secret and an entry name"); return; }
    let value;
    try { value = JSON.parse(valueIn.value); }
    // never the parser's own message, which quotes what was typed
    catch { toast("the entry value must be valid JSON", 4000, { error: true }); return; }
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      toast('the entry value must be a JSON object, e.g. {"host": …}', 4000, { error: true }); return;
    }
    takeSecret(valueIn);
    await api(`${BASE}/${encodeURIComponent(key)}/entry`, { method: "PUT", body: { name, value } });
    toast(`${key} · ${name} saved`);
    nameIn.value = "";
    await reload();
  });
  return el("details", { class: "panel mt", "data-add": "map-entry" },
    el("summary", {}, "+ add map entry"),
    el("div", { class: "muted small mt" }, "Add or replace ONE entry of a JSON-map secret — the other entries stay untouched and their values are never shown."),
    el("div", { class: "row mt" }, keyIn, nameIn),
    el("div", { class: "mt" }, valueIn),
    el("div", { class: "row mt" }, btn));
}
