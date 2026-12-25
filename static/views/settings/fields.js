// The form fields the endpoint, model and decision cards share.

import { el } from "/static/lib/util.js";

/** `control` under its label; `hint` is a node beneath it. */
export const field = (label, control, hint = null) =>
  el("label", { class: "field" }, el("span", {}, label), control, hint);

/** A <select> whose options are their own values. */
export function choice(values, current) {
  const sel = el("select", {}, values.map((v) => el("option", {}, v)));
  if (current) sel.value = current;
  return sel;
}

/** A number field's value, null when it is blank: blank means "inherit", which is not 0. */
export const numberOrNull = (input) => (input.value.trim() ? Number(input.value) : null);

/** A card's folded editor. */
export const editFold = (...body) => el("details", { class: "mt" },
  el("summary", { style: "cursor:pointer;font-size:12px" }, "edit fields"), ...body);

/** The folded form that adds one more of what the section lists. */
export const addFold = (title, ...body) => el("details", { class: "panel mt" },
  el("summary", { style: "cursor:pointer;font-weight:600" }, title), ...body);

/** The caution under a temperature field. It stands on every endpoint kind, because a kind is a
 *  wire and says nothing about the model behind it; the retry is otherwise invisible. */
export function temperatureHint() {
  return el("span", { class: "hint" },
    "rejected by current Claude models — they are steered with the role's effort (set on the "
    + "routine page), and a value here costs a retry per turn");
}
