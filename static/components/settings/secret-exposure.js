// A subject's exposure to the SHARED secrets store: one three-state dial per store name, over the
// `secret:` rows of its `grants:` mapping (true exposes, false withholds, no row asks on first use).
//
// The routine page and a conversation share the dials and not the write. The routine page moves a
// draft that is saved whole; a conversation has no draft, so its dial writes ONE named row: a
// whole-mapping save from a page that cannot re-read first would drop a row a decision added.

import { api } from "/static/data/api.js";
import { act, el, skeleton } from "/static/lib/util.js";

//: The entity class of a store name in a `grants:` mapping.
export const SECRET = "secret:";

/** The store's names as `{keys}`, with an `error` the caller renders when it cannot be read. */
export function secretStore() {
  return api("/api/settings/secrets").catch((err) => ({ error: err.message, keys: [] }));
}

/** The `secret:` rows of a `grants:` mapping, keyed by store name. */
export function exposureRows(grants) {
  return Object.fromEntries(Object.entries(grants || {})
    .filter(([entity]) => entity.startsWith(SECRET))
    .map(([entity, granted]) => [entity.slice(SECRET.length), granted]));
}

/** One dial per name in `names`, over `rows` ({name: bool}). `onSet(name, value, select)` does what
 *  that page's change means; `value` is true, false, or null for undecided. A name missing from
 *  `keys`, what the store holds now, is shown and marked: the engine still honours its row. */
export function exposureDials(names, rows, onSet, { keys = [] } = {}) {
  if (!names.length) return el("div", { class: "muted small" }, "no secrets in the store yet");
  return el("div", {}, names.map((name) => {
    const dial = el("select", { "data-nopersist": true },
      el("option", { value: "" }, "ask on first use"),
      el("option", { value: "true" }, "expose"),
      el("option", { value: "false" }, "withhold"));
    dial.value = name in rows ? String(!!rows[name]) : "";
    dial.onchange = () => onSet(name, dial.value === "" ? null : dial.value === "true", dial);
    return el("div", { class: "row", style: "margin:5px 0", "data-secret-row": name },
      el("code", { class: "small", style: "min-width:240px" }, name), dial,
      keys.includes(name) ? null
        : el("span", { class: "muted small" }, "not in the store (stale entry)"));
  }));
}

/** The card of a subject that writes on click: rows read from `base`'s router, one written per
 *  change. The dials are redrawn from what the server answers, never from the press. */
export function secretExposureCard(slug, { base = "/api/conversations" } = {}) {
  const root = `${base}/${slug}/secret-exposure`;
  const box = el("div", { "data-exposure-card": "" }, skeleton(["50%"]));

  async function set(name, value, dial) {
    const said = value === null ? `${name}: asked on first use`
      : `${name}: ${value ? "exposed" : "withheld"}`;
    if (await act(dial, () => api(root, { method: "PUT", body: { name, expose: value } }), said)) {
      load();
    }
  }

  async function load() {
    let body, store;
    try { [body, store] = await Promise.all([api(root), secretStore()]); }
    catch (err) { box.replaceChildren(el("div", { class: "muted" }, err.message)); return; }
    const rows = body.exposure || {};
    const keys = store.keys || [];
    const names = [...new Set([...keys, ...Object.keys(rows)])].sort();
    box.replaceChildren(
      ...(store.error ? [el("div", { class: "muted small" }, store.error)] : []),
      exposureDials(names, rows, set, { keys }));
  }

  load();
  return box;
}
