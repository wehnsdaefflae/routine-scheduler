// The OAuth binding card: one connected account per provider, whose access token the engine
// injects into the utils that declare it. A routine and a conversation bind alike.

import { api } from "/static/data/api.js";
import { act, el, skeleton } from "/static/lib/util.js";

/** One provider's select. A bound account that is not connected stays selected and marked: a
 *  binding may be made ahead of connecting, and a save must not drop it unseen. */
function accountSelect(accounts, bound) {
  const select = el("select", { "data-nopersist": true }, el("option", { value: "" }, "— none —"),
    accounts.map((account) => el("option", { value: account }, account)));
  if (bound && !accounts.includes(bound)) {
    select.append(el("option", { value: bound }, `${bound} (not connected)`));
  }
  select.value = bound;
  return select;
}

/** Edit the {provider: account} map `bound`. With `onSave(map)` the card carries its own save
 *  button; with `onChange(map)` it carries none and reports the whole map at every change, to a
 *  caller that keeps a draft. */
export function connectionsCard(bound, { onSave, onChange } = {}) {
  const selects = {};
  const current = () => Object.fromEntries(Object.entries(selects)
    .filter(([, select]) => select.value).map(([provider, select]) => [provider, select.value]));
  const box = el("div", { class: "panel" }, skeleton(["50%"]));

  function paint(oauth) {
    box.replaceChildren(el("div", { class: "muted small", style: "margin-bottom:8px" },
      "Bind an OAuth account per provider so util calls act as that account — its access token "
      + "is injected into utils that declare it (e.g. NOTION_ACCESS_TOKEN), and a provider left "
      + "unbound reaches the run as no account at all. Connect accounts in ",
      el("a", { href: "#/settings?section=connections" }, "Settings → Connections"), "."));
    for (const { id, name } of oauth.providers || []) {
      const accounts = (oauth.connections || []).filter((c) => c.provider === id)
        .map((c) => c.account);
      const select = accountSelect(accounts, bound?.[id] || "");
      if (onChange) select.onchange = () => onChange(current());
      selects[id] = select;
      box.append(el("div", { class: "row", style: "margin:5px 0", "data-conn-row": id },
        el("span", { class: "ref-tag", style: "min-width:92px;text-align:center" }, name),
        select.options.length > 1 ? select
          : el("span", { class: "muted small" }, "no connected accounts — connect one in Settings")));
    }
    if (onSave) {
      const save = el("button", { class: "btn primary" }, "save connections");
      save.onclick = () => act(save, () => onSave(current()), "connections saved");
      box.append(el("div", { class: "row mt" }, save));
    }
  }

  api("/api/settings/oauth").then(paint)
    .catch((err) => box.replaceChildren(el("div", { class: "muted" }, err.message)));
  return box;
}
