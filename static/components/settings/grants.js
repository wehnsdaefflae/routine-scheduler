// The settled rows of a subject's `grants:` mapping, each with the press that clears it: the
// deny-forever rows (false) and the allow-forever ones (true). Clearing either leaves the entity
// undecided, asked on first use again. The shared store's `secret:` rows have their own dials
// (secret-exposure.js), which also says why a conversation writes row by row and a routine whole.

import { api } from "/static/data/api.js";
import { act, el, skeleton } from "/static/lib/util.js";
import { SECRET } from "/static/components/settings/secret-exposure.js";

/** The entities a `grants:` mapping denies for good, sorted: its false rows of any class but
 *  `secret:`. */
export function declinedIds(grants) {
  return Object.entries(grants || {})
    .filter(([entity, granted]) => granted === false && !entity.startsWith(SECRET))
    .map(([entity]) => entity).sort();
}

/** One row per entity with its remove button; `onRemove(entity, button)` does what that page's press
 *  means. `attr` names the row's hook and `empty` the line that says there is none. */
export function declinedRows(ids, onRemove, { attr = "data-declined-row",
                                              empty = "nothing declined",
                                              title = "make it requestable again" } = {}) {
  if (!ids.length) return el("div", { class: "muted small" }, empty);
  return el("div", {}, ids.map((entity) => {
    const remove = el("button", { type: "button", class: "btn small", title }, "remove");
    remove.onclick = () => onRemove(entity, remove);
    return el("div", { class: "row", style: "margin:5px 0", [attr]: entity },
      el("code", { class: "small", style: "min-width:240px" }, entity), remove);
  }));
}

/** A card that writes on click: its rows come from the router's `root`, under `key`, and one is
 *  cleared per press. A refused clear leaves the row on screen. `said(entity)` words the success. */
function clearableCard(root, { key, cardAttr, said, ...rowOptions }) {
  const box = el("div", { [cardAttr]: "" }, skeleton(["50%"]));

  async function clear(entity, button) {
    const cleared = await act(button,
      () => api(`${root}/clear`, { method: "POST", body: { entity } }), said(entity));
    if (cleared) load();
  }

  async function load() {
    let body;
    try { body = await api(root); }
    catch (err) { box.replaceChildren(el("div", { class: "muted" }, err.message)); return; }
    box.replaceChildren(declinedRows(body[key] || [], clear, rowOptions));
  }

  load();
  return box;
}

/** The deny-forever rows a subject carries. */
export function declinedAccessCard(slug, { base = "/api/conversations" } = {}) {
  return clearableCard(`${base}/${slug}/declined`, {
    key: "declined", cardAttr: "data-declined-card",
    said: (entity) => `${entity} is requestable again` });
}

/** The allow-forever rows a subject holds. The server selects them, `secret:` ones included. */
export function heldGrantsCard(slug, { base = "/api/conversations" } = {}) {
  return clearableCard(`${base}/${slug}/grants`, {
    key: "held", cardAttr: "data-held-card", attr: "data-held-row",
    empty: "nothing granted forever", title: "withdraw it (asked on first use again)",
    said: (entity) => `${entity} is undecided again` });
}
