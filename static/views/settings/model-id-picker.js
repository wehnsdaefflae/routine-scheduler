// The model-id field: a <select> of the ids an endpoint ITSELF says it serves, and a plain text box
// when it cannot say, with the reason beside it. An id already chosen stays selectable and is
// marked when the listing lacks it: opening a card must never change the config.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";

const FRESH_MS = 30_000;

/** The endpoints' listings for one page: every model form asks for one, so an answer is shared for
 *  a short while. `get(name)` resolves `{ ok, ids }` or `{ ok: false, error }` and never rejects;
 *  `forget(name)` is for an endpoint that was just changed. */
export function modelIdListings() {
  const asked = new Map();   // endpoint name → { at, answer }
  return {
    get(name) {
      const hit = asked.get(name);
      if (hit && Date.now() - hit.at < FRESH_MS) return hit.answer;
      const answer = api(`/api/settings/endpoints/${encodeURIComponent(name)}/model-ids`)
        .catch((err) => ({ ok: false, error: err.message }));
      asked.set(name, { at: Date.now(), answer });
      return answer;
    },
    forget(name) { asked.delete(name); },
  };
}

/** `{ node, value(), setEndpoint(name) }`. `node` is a block — the control, then a line with the
 *  count or the reason — that goes into a `label.field`; `setEndpoint` asks that endpoint. */
export function modelIdPicker({ listings, value = "", placeholder = "model id", label = "model id" }) {
  let current = value;
  const reads = newestRead();
  const hint = el("div", { class: "muted small" });
  let control = textBox();
  const node = el("div", {}, control, hint);

  function textBox() {
    const input = el("input", { type: "text", value: current, placeholder, "aria-label": label,
      style: "width:220px" });
    input.oninput = () => { current = input.value; };
    return input;
  }

  function dropdown(ids) {
    const sel = el("select", { "aria-label": label },
      current ? null : el("option", { value: "" }, "— choose a model id —"),
      current && !ids.includes(current)
        ? el("option", { value: current }, `${current} (not listed)`) : null,
      ids.map((id) => el("option", { value: id }, id)));
    sel.value = current;
    sel.onchange = () => { current = sel.value; };
    return sel;
  }

  function show(next) { control.replaceWith(next); control = next; }

  async function setEndpoint(name) {
    const isNewest = reads.begin();
    if (!name) return;
    hint.textContent = "asking the endpoint which models it serves…";
    const listing = await listings.get(name);
    if (!isNewest()) return;
    if (listing.ok && listing.ids.length) {
      hint.textContent = `${listing.ids.length} offered by this endpoint`;
      show(dropdown(listing.ids));
      return;
    }
    hint.textContent = listing.ok
      ? "this endpoint lists no models (a proxy lists none for a signed-out account) — type the id"
      : `${listing.error} — type the id`;
    if (control.tagName !== "INPUT") show(textBox());
  }

  return { node, value: () => control.value.trim(), setEndpoint };
}
