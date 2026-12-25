// The consent scopes of one provider, on its row in Settings → Connections: grouped by the API each
// one belongs to, edited in place, counted against the provider's ceiling and compared with what
// each connected account was GRANTED. Saving changes no token, only a reconnect does, so the gap
// between the two is what this shows. The server owns the rules: it normalizes, refuses and warns.

import { api } from "/static/data/api.js";
import { act, chip, el, toast } from "/static/lib/util.js";

const BARE = new Set(["openid", "email", "profile"]);

/** `drive.readonly` → the provider's full scope URL, as the server will read it. */
function normalize(p, raw) {
  const s = raw.trim();
  return (!p.scope_base || !s || s.includes("://") || BARE.has(s)) ? s : p.scope_base + s;
}

/** The API a scope belongs to, read off its URL (`…/auth/gmail.modify` → `gmail`). */
function apiOf(scope) {
  return BARE.has(scope) ? "openid" : scope.replace(/\/+$/, "").split("/").pop().split(".")[0];
}

const short = (p, s) => (p.scope_base && s.startsWith(p.scope_base) ? s.slice(p.scope_base.length) : s);

/** One provider's editor. `connections` are its connected accounts; `reconnect(provider, account)`
 *  starts the consent for one of them. */
export function scopeEditor(p, connections, { reload, reconnect }) {
  let list = [...(p.requested || [])];
  const box = el("div", { class: "panel", style: "margin:4px 0 10px 82px", "data-scope-editor": p.id });
  const edit = (next) => { list = next; paint(); };

  function paint() {
    const over = Boolean(p.max_scopes && list.length > p.max_scopes);
    const said = (words, colour) => words.map((w) => el("div", { class: "small", style: `color:${colour}` }, w));
    box.replaceChildren(...[
      headLine(p, list.length, over),
      p.scope_prefixes?.length
        ? el("div", { class: "muted small" }, `only ${p.scope_prefixes.map((x) => short(p, x)).join(", ")}…`
          + " — the API refuses a token carrying anything else") : null,
      ...scopeRows(p, list, edit),
      ...said(p.scope_errors || [], "var(--err)"),
      ...said(p.scope_warnings || [], "var(--warn)"),
      addRow(p, list, edit),
      ...connections.map((c) => grantLine(p, c, list)),
      saveRow(over || !list.length),
    ].filter(Boolean));
  }

  function saveRow(disabled) {
    const save = async (account) => {
      const r = await api(`/api/settings/oauth/${p.id}/scopes`, { method: "PUT", body: { scopes: list } });
      for (const w of r.warnings || []) toast(w, 6000);
      if (account) await reconnect(p.id, account);
      else reload();
    };
    const only = el("button", { class: "btn small primary", "data-scope-save": "", disabled }, "save scopes");
    only.onclick = () => act(only, () => save(null), "scopes saved — reconnect to apply them");
    return el("div", { class: "row mt" }, only, connections.map((c) => {
      const btn = el("button", { class: "btn small", "data-scope-save-reconnect": c.account, disabled },
        `save & reconnect ${c.account}`);
      btn.onclick = () => act(btn, () => save(c.account));
      return btn;
    }));
  }

  paint();
  return box;
}

const outLink = (href, text, attrs = {}) => el("a", { href, target: "_blank", rel: "noopener", ...attrs }, text);

/** The count against the ceiling, and the provider's own pages that settle a scope. */
function headLine(p, count, over) {
  return el("div", { class: "row small" },
    el("span", { "data-scope-count": "", style: over ? "color:var(--err);font-weight:600" : "" },
      `${count}${p.max_scopes ? ` / ${p.max_scopes}` : ""} scopes`),
    p.scope_docs ? outLink(p.scope_docs, "Google's scope list ↗") : null,
    p.creds_from ? el("span", { class: "muted" }, `uses the ${p.creds_from} OAuth app`) : null,
    // where a scope's API is ENABLED: a granted scope is refused until it is
    p.console?.enabled_apis ? outLink(p.console.enabled_apis, "enabled APIs ↗", { "data-console": "apis" }) : null,
    p.console?.consent ? outLink(p.console.consent, "consent screen ↗", { "data-console": "consent" }) : null);
}

/** One row per API: its console page, and its scopes, each removable. */
function scopeRows(p, list, edit) {
  const groups = {};
  for (const s of list) (groups[apiOf(s)] ||= []).push(s);
  return Object.keys(groups).sort().map((name) => el("div", { class: "row small",
    style: "flex-wrap:wrap;gap:4px;margin:3px 0", "data-scope-group": name },
    el("span", { style: "width:110px;font-weight:600" }, name),
    p.console?.api?.[name] ? outLink(p.console.api[name], "console ↗", { class: "small",
      "data-console-api": name, title: `find the ${name} API in your Cloud project — enable it there` }) : null,
    ...groups[name].map((s) => el("span", { class: "chip", "data-scope": s }, short(p, s),
      el("button", { class: "btn small ghost", title: `remove ${s}`, "data-scope-remove": s,
        onclick: () => edit(list.filter((v) => v !== s)) }, "×")))));
}

function addRow(p, list, edit) {
  const input = el("input", { type: "text", style: "flex:1", "data-nopersist": true,
    placeholder: p.scope_base ? "drive.readonly, or a full scope URL" : "scope" });
  const add = () => {
    const fresh = input.value.split(/[\s,]+/).map((v) => normalize(p, v)).filter(Boolean);
    edit([...new Set([...list, ...fresh])]);
  };
  input.onkeydown = (e) => { if (e.key === "Enter") add(); };
  return el("div", { class: "row mt" }, input, el("button", { class: "btn small", onclick: add }, "add"));
}

/** What an account was granted against the list as edited: a scope arrives only with a reconnect,
 *  and one no longer requested stays on the token until then. */
function grantLine(p, account, list) {
  const have = new Set(account.scopes || []);
  const missing = list.filter((s) => !have.has(s)).length;
  const extra = [...have].filter((s) => !list.includes(s)).length;
  const said = [missing ? `${missing} not granted yet (reconnect)` : "",
    extra ? `${extra} granted but no longer requested` : ""].filter(Boolean).join(" · ");
  return el("div", { class: "small", "data-scope-account": account.account },
    el("span", { style: "font-weight:600" }, `${p.id}:${account.account}`), " — ",
    chip(said || "granted exactly this list", said ? "partial" : "ok"));
}
